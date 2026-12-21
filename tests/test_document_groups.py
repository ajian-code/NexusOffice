"""Caller navigation counts follow the same visibility rules as document listing."""

from contextlib import closing

from tests.support import ServiceCase, pptx


class Tests(ServiceCase):
    def test_counts_include_empty_disabled_callers_and_exclude_storage_previews(self):
        admin = self.administrator()
        self.new_client(admin)
        active = self.upload()
        deleted = self.upload()
        preview = self.upload()
        self.client.post("/api/v1/files", headers=self.beta, files={"file": ("beta.pptx", pptx())})
        self.client.delete(f"/api/v1/files/{deleted}", headers=admin)
        with closing(self.runtime.database()) as db, db:
            db.execute("UPDATE files SET kind='storage-preview' WHERE id=?", (preview,))
            db.execute("UPDATE clients SET enabled=0 WHERE id='beta'")
        response = self.client.get("/api/v1/admin/document-groups", headers=admin)
        self.assertEqual(response.status_code, 200)
        groups = {group["id"]: group for group in response.json()["groups"]}
        self.assertEqual(set(groups), {"alpha", "beta", "gamma"})
        self.assertEqual((groups["alpha"]["active"], groups["alpha"]["deleted"]), (1, 1))
        self.assertTrue(groups["alpha"]["local"])
        self.assertFalse(groups["beta"]["local"])
        self.assertEqual(groups["beta"]["active"], 1)
        self.assertEqual(groups["gamma"]["active"], 0)
        self.client.post(f"/api/v1/files/{deleted}/restore", headers=admin)
        self.client.delete(f"/api/v1/files/{active}", headers=admin)
        self.client.delete(f"/api/v1/files/{active}/purge", headers=admin)
        groups = self.client.get("/api/v1/admin/document-groups", headers=admin).json()["groups"]
        for group in groups:
            for deleted in (False, True):
                listing = self.client.get(
                    "/api/v1/files",
                    params={"page": 1, "clientId": group["id"], "deleted": deleted},
                    headers=admin,
                ).json()
                self.assertEqual(group["deleted" if deleted else "active"], listing["total"])

    def test_group_metadata_requires_admin_workspace_credentials(self):
        for credentials in ({}, self.alpha, self.beta, self.workspace()):
            response = self.client.get("/api/v1/admin/document-groups", headers=credentials)
            self.assertIn(response.status_code, (401, 403))
