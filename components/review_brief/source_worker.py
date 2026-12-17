"""Run one fixed, read-only release command in an isolated platform process."""

from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[2]


def main():
    platform, store, command, *args = sys.argv[1:]
    component = ROOT / "components" / ("jd" if platform == "jd" else "ali")
    sys.path[:0] = [str(component), str(ROOT / "components" / "jd")]
    os.chdir(component)
    extension_id = json.loads((ROOT / "extension/bridge-config.json").read_text("utf8"))["extension_id"]
    for prefix in ("JD", "JD_STORES", "SYCM", "ALIMAMA", "TB_ACCOUNT"):
        os.environ[prefix + "_ONLY_EXTENSION_IDS"] = extension_id
    for prefix in ("SYCM", "ALIMAMA"):
        os.environ[prefix + "_MODE"] = "extension"

    from tb.cli import main as release_main

    if platform == "jd":
        if command == "identity":
            return release_main(["stores", "list", "--platform", "jd"])
        return release_main(["jd", command, *args, "--store", store])

    from shopdate_workflows.source import current_symc, verify_symc_identity
    from tb.core import transport

    if command == "identity":
        verify_symc_identity(current_symc(), store)
        print(json.dumps({"store_key": store}))
        return 0

    original_make, original_release = transport.make_client, transport.release
    clients = []

    def checked_identity(client):
        server = getattr(client, "_bridge_server", None)
        if server is None:
            raise ValueError("required extension client absent")
        verify_symc_identity(current_symc(server), store)

    def make_client(route):
        client = original_make(route)
        try:
            checked_identity(client)
        except Exception:
            original_release(client)
            raise
        clients.append(client)
        return client

    def release(client):
        if client in clients:
            clients.remove(client)
            try:
                checked_identity(client)
            finally:
                original_release(client)

    transport.make_client, transport.release = make_client, release
    output = io.StringIO()
    try:
        with redirect_stdout(output):
            if command == "scene-daily":
                from tb.platforms.alimama.cli import main as ads_main
                code = ads_main([command, *args])
            else:
                code = release_main(["sycm", command, *args])
    finally:
        for client in clients[:]:
            release(client)
    if not code:
        print(output.getvalue())
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
