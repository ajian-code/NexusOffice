"""Assemble startup assets from the pinned Docs image before nginx starts."""

import gzip
import json
import re
import sys
from pathlib import Path

APPS = Path("/var/www/onlyoffice/documentserver/web-apps/apps")
OUTPUT = Path("/tmp/office-start")
DEPS = re.compile(r"(?:define|require)\s*\(\s*\[(.*?)\]", re.S)
MODULE = re.compile(r"""['"]((?:text!)?(?:common/main/lib|\w+editor/main/app)/[\w./-]+)['"]""")
ANONYMOUS = re.compile(r"(?m)^define\((?=\s*\[)")

# Fetch the SDK while RequireJS loads its prerequisites. Keep the original execution order.
SDK = """(function () {
    const link = document.createElement("link");
    link.rel = "preload";
    link.as = "script";
    link.href = "../../../../sdkjs/%s/sdk-all.js";
    document.head.append(link);
})();"""

# AllFonts.js assigns IDs when Docs starts. A different font mount can change the ID.
FONT = """if (new URLSearchParams(location.search).get("lang")?.startsWith("zh")) {
        const font = window.__fonts_infos?.find(face => face[0] === "SimSun");
        const file = font && window.__fonts_files?.[font[1]];
        if (file) {
            const link = document.createElement("link");
            link.rel = "preload";
            link.as = "fetch";
            link.crossOrigin = "anonymous";
            link.href = "../../../../fonts/" + file;
            document.head.append(link);
        }
    }
    """


def dependencies(source):
    for block in DEPS.findall(source):
        yield from MODULE.findall(re.sub(r"//[^\n]*", "", block))


# Docs 10.0 checks for pending local and remote edits on this timer. Keep its
# native lock, history and save checks. Leave unfamiliar SDK builds untouched.
SYNC_TICK = re.compile(
    rb"(IS_NATIVE_EDITOR\|\|setInterval\(function\(\)\{\w+\.(?:A6f|SPi|Sgi)\(\)\},\s*)40\)"
)


def sync_interval(data):
    result, matches = SYNC_TICK.subn(rb"\g<1>20)", data)
    return result if matches == 1 else data


# Docs 10.0 can replay a queued, pre-join participant list over the auth reply.
# Match only the pinned SDK callback, never filter live membership or waitAuth.
QUEUED_LIST = {
    "word": ("x.f9f(v)", "v", "x.$Zc", "x.XKa[x.XKb]"),
    "cell": ("y.Psg(u)", "u", "y.D8c", "y.AQa[y.NSb]"),
    "slide": ("x.X4f(u)", "u", "x.VRc", "x.zFa[x.VCb]"),
}


def keep_auth_members(data, sdk):
    call, msg, index, member = QUEUED_LIST[sdk]
    queued = "push(function(){" + call + "})"
    if data.count(queued.encode()) != 1:
        return data
    guard = (
        f"if(!{msg}.waitAuth && {member} && {msg}.participants?.length && "
        f"{msg}.participants.every(p=>Number.isInteger(p.indexUser) && p.indexUser<{index}))"
        "return;"
    )
    return data.replace(queued.encode(), queued.replace(call, guard + call).encode())


def write_asset(output, data):
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(data)
    output.with_suffix(".js.gz").write_bytes(gzip.compress(data, compresslevel=5, mtime=0))


def bundle(editor, sdk):
    main = f"{editor}editor/main"
    entry = (APPS / main / "app.js").read_text()
    pending = ["common/main/lib/component/Window", *dependencies(entry)]
    modules = {}
    while pending:
        key = pending.pop()
        if key in modules or ".." in key:
            continue
        if key.startswith("text!"):
            template = json.dumps((APPS / key[5:]).read_text(), ensure_ascii=False)
            modules[key] = f"define('{key}', [], function() {{ return {template} }});"
            continue
        path = APPS / (key + ".js")
        if not path.is_file():
            continue
        source = path.read_text()
        # Leave shims, global scripts and lazy modules to the native loader.
        if len(ANONYMOUS.findall(source)) == 1:
            modules[key] = ANONYMOUS.sub(f"define('{key}',", source, count=1)
            pending.extend(dependencies(source))

    # Docs 10.0 uses Window and the Bootstrap tooltip before declaring them.
    entry = entry.replace("shim: {", 'shim: {tip: {deps: ["common/main/lib/mods/tooltip"]},')
    entry = entry.replace("if (Backbone.History", FONT + "if (Backbone.History", 1)
    entry = entry.replace(
        "Common.Locale.apply(",
        """function startOffice(start) {
        Common.Locale.apply(function () { require(["common/main/lib/component/Window"], start); });
    }
    startOffice(""",
        1,
    )
    data = "\n;\n".join([SDK % sdk, *modules.values(), entry]).encode()
    write_asset(OUTPUT / main / "app.js", data)


def converter_scripts(sdk, extension):
    # Run the same native workbook recalculation as Ctrl+Alt+F9, without
    # recording a user operation in collaborative history.
    start = (sdk / "cell/sdk-all-min.js").read_bytes()
    hook = b".fkj=function(){this.Ld.Ve.dka();"
    script = (sdk / "cell/sdk-all.js").read_bytes()
    if start.count(hook) != 1 or b"this.Ve.ytb(H);this.Ve.dka()" not in script:
        raise SystemExit("表格重算接口不匹配，请复核转换器适配")
    start = start.replace(hook, b".fkj=function(){this.Ld.Ve.ytb(this.Ld.hSa());this.Ld.Ve.dka();")
    let = extension.read_bytes().replace(b"export function ", b"function ")
    return {
        "sdk-all-min.js": start,
        "sdk-all.js": script + b"\n;(function(){\n" + let + b"\ninstallLet(window);})();\n",
    }


def prepare_converter(check):
    # Point the renderer at its own SDK directory. Keep browser assets and
    # upstream JS intact. Never reuse bytecode built for a different script.
    base = APPS.parents[1]
    sdk = base / "sdkjs"
    target = OUTPUT / "renderer"
    cell = target / "cell"
    conf = base / "server/FileConverter/bin/DoctRenderer.config"
    config = conf.read_text()
    tag = f"<sdkjs>{target}</sdkjs>"
    scripts = converter_scripts(sdk, Path("/opt/office-bridge/spreadsheet.js"))
    if check:
        if tag not in config or any((cell / k).read_bytes() != v for k, v in scripts.items()):
            raise SystemExit("表格转换器脚本与工作台不一致")
        return
    cell.mkdir(parents=True, exist_ok=True)
    for path in sdk.iterdir():
        if path.name != "cell" and not (target / path.name).exists():
            (target / path.name).symlink_to(path)
    (cell / "sdk-all.cache").unlink(missing_ok=True)
    for name, data in scripts.items():
        (cell / name).write_bytes(data)
    config = config.replace("<sdkjs>../../../sdkjs</sdkjs>", tag)
    if tag not in config:
        raise SystemExit("表格转换器路径不匹配")
    conf.write_text(config)


if __name__ == "__main__":
    prepare_converter("--check" in sys.argv)
    for editor, sdk in (("document", "word"), ("presentation", "slide"), ("spreadsheet", "cell")):
        path = Path("sdkjs") / sdk / "sdk-all-min.js"
        content = (APPS.parents[1] / path).read_bytes()
        timed = sync_interval(content)
        guarded = keep_auth_members(timed, sdk)
        if "--check" in sys.argv:
            if timed == content or guarded == timed or (OUTPUT / path).read_bytes() != guarded:
                raise SystemExit(f"{sdk} SDK 协同适配不匹配，请检查 tools/prepare_editors.py")
            continue
        bundle(editor, sdk)
        write_asset(OUTPUT / path, guarded)
