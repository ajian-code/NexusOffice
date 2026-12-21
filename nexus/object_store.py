from contextlib import closing

from fastapi import HTTPException

from nexus.office import media_type


def stream_chunks(body):
    if hasattr(body, "iter_bytes"):
        yield from body.iter_bytes(block_size=256 * 1024)
    else:
        while chunk := body.read(256 * 1024):
            yield chunk


class ObjectStore:
    def __init__(self, config: dict, *, probe=False):
        self.config = config
        if config["provider"] == "s3":
            import boto3
            from botocore.config import Config

            self.client = boto3.client(
                "s3",
                endpoint_url=config["endpoint"],
                region_name=config["region"] or "us-east-1",
                aws_access_key_id=config["accessKeyId"],
                aws_secret_access_key=config["secretAccessKey"],
                config=Config(
                    signature_version="s3v4",
                    request_checksum_calculation="when_required",
                    response_checksum_validation="when_required",
                    connect_timeout=3 if probe else 5,
                    read_timeout=3 if probe else 20,
                    retries={"max_attempts": 0 if probe else 1},
                    s3={
                        "addressing_style": "path" if config["pathStyle"] else "virtual",
                        "payload_signing_enabled": False,
                    },
                ),
            )
        else:
            import alibabacloud_oss_v2 as oss

            cfg = oss.config.load_default()
            cfg.region = config["region"]
            cfg.endpoint = config["endpoint"]
            cfg.use_cname = config["cname"]
            cfg.connect_timeout = 3 if probe else 5
            cfg.readwrite_timeout = 3 if probe else 20
            cfg.credentials_provider = oss.credentials.StaticCredentialsProvider(
                config["accessKeyId"], config["secretAccessKey"]
            )
            self.client = oss.Client(cfg)

    def key(self, name: str) -> str:
        return "/".join(part for part in (self.config["prefix"], name) if part)

    def size(self, name: str) -> int:
        if self.config["provider"] == "s3":
            return self.client.head_object(Bucket=self.config["bucket"], Key=self.key(name))[
                "ContentLength"
            ]
        import alibabacloud_oss_v2 as oss

        return self.client.head_object(
            oss.HeadObjectRequest(bucket=self.config["bucket"], key=self.key(name))
        ).content_length

    def put(self, name: str, content: bytes):
        if self.config["provider"] == "s3":
            self.client.put_object(
                Bucket=self.config["bucket"],
                Key=self.key(name),
                Body=content,
                ContentType=media_type(name),
            )
        else:
            import alibabacloud_oss_v2 as oss

            self.client.put_object(
                oss.PutObjectRequest(
                    bucket=self.config["bucket"],
                    key=self.key(name),
                    body=content,
                    content_type=media_type(name),
                )
            )

    def upload(self, name: str, content: bytes, content_type: str):
        """Upload a user file without replacing an existing object."""
        if self.config["provider"] == "s3":
            self.client.put_object(
                Bucket=self.config["bucket"],
                Key=self.key(name),
                Body=content,
                ContentType=content_type,
                IfNoneMatch="*",
            )
        else:
            import alibabacloud_oss_v2 as oss

            self.client.put_object(
                oss.PutObjectRequest(
                    bucket=self.config["bucket"],
                    key=self.key(name),
                    body=content,
                    content_type=content_type,
                    forbid_overwrite=True,
                )
            )

    def list_objects(self, search: str = "", cursor: str = "", directory: str = "") -> dict:
        prefix = self.key("") + ("/" if self.config["prefix"] else "")
        if self.config["provider"] == "s3":
            options = {
                "Bucket": self.config["bucket"],
                "Prefix": prefix + directory + search,
                "MaxKeys": 50,
                "Delimiter": "/",
            }
            if cursor:
                options["ContinuationToken"] = cursor
            result = self.client.list_objects_v2(**options)
            objects = [
                {
                    "name": item["Key"][len(prefix) :],
                    "size": item["Size"],
                    "updatedAt": item["LastModified"].isoformat(),
                }
                for item in result.get("Contents", [])
                if item["Key"].startswith(prefix)
            ]
            next_cursor = result.get("NextContinuationToken", "")
            folders = [item["Prefix"][len(prefix) :] for item in result.get("CommonPrefixes", [])]
        else:
            import alibabacloud_oss_v2 as oss

            result = self.client.list_objects_v2(
                oss.ListObjectsV2Request(
                    bucket=self.config["bucket"],
                    prefix=prefix + directory + search,
                    delimiter="/",
                    max_keys=50,
                    continuation_token=cursor or None,
                )
            )
            objects = [
                {
                    "name": item.key[len(prefix) :],
                    "size": item.size,
                    "updatedAt": item.last_modified.isoformat(),
                }
                for item in result.contents or []
                if item.key.startswith(prefix)
            ]
            next_cursor = result.next_continuation_token or ""
            folders = [item.prefix[len(prefix) :] for item in result.common_prefixes or []]
        return {"objects": objects, "folders": folders, "nextCursor": next_cursor}

    def open(self, name: str):
        if self.config["provider"] == "s3":
            return self.client.get_object(Bucket=self.config["bucket"], Key=self.key(name))["Body"]
        import alibabacloud_oss_v2 as oss

        return self.client.get_object(
            oss.GetObjectRequest(bucket=self.config["bucket"], key=self.key(name))
        ).body

    def get(self, name: str, limit: int) -> bytes:
        data = bytearray()
        with closing(self.open(name)) as body:
            for chunk in stream_chunks(body):
                if len(data) + len(chunk) > limit:
                    raise HTTPException(413, "FILE_TOO_LARGE")
                data.extend(chunk)
        return bytes(data)

    def delete(self, name: str):
        if self.config["provider"] == "s3":
            self.client.delete_object(Bucket=self.config["bucket"], Key=self.key(name))
        else:
            import alibabacloud_oss_v2 as oss

            self.client.delete_object(
                oss.DeleteObjectRequest(bucket=self.config["bucket"], key=self.key(name))
            )
