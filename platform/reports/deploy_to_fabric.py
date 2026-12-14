"""Deploy the semantic models and reports in this folder to a Fabric workspace.

    python platform/reports/deploy_to_fabric.py --workspace-id <id>

- Reads every *.SemanticModel and *.Report folder here; the repo stays the source.
- The model reads the domain Lakehouses' gold tables through the workspace's SQL endpoint
  (DirectQuery). The endpoint is looked up at deploy time and fills LAKELOGIC_FABRIC_SQL_ENDPOINT;
  the files keep the placeholder. Each Lakehouse endpoint's metadata is refreshed first, so newly
  written tables are visible to the model.
- Creates each item, or updates its definition when one with the same display name exists.
- Items go in the workspace's top-level "reports" folder, created if missing.
- A report's byPath dataset reference is rewritten to point at the deployed model.
- Signs in with the Azure CLI (`az login`). Holds no credentials: after the first deploy, sign in
  once under the semantic model's settings in Fabric (Data source credentials, OAuth2).
"""
import argparse
import base64
import json
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.request

HERE = pathlib.Path(__file__).resolve().parent
API = "https://api.fabric.microsoft.com/v1"


def token() -> str:
    out = subprocess.run("az account get-access-token --resource https://api.fabric.microsoft.com --query accessToken -o tsv",
                         capture_output=True, text=True, shell=True)
    if out.returncode != 0 or not out.stdout.strip():
        sys.exit("Sign in with `az login` first.")
    return out.stdout.strip()


def call(tok, method, url, body=None):
    req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as r:
            raw = r.read()
            return r.status, dict(r.headers), json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read().decode(errors="replace")


def wait(tok, status, headers, what):
    loc = headers.get("Location") or headers.get("location")
    while status == 202 and loc:
        time.sleep(3)
        status, headers, res = call(tok, "GET", loc)
        state = res.get("status") if isinstance(res, dict) else None
        if state == "Failed":
            sys.exit(f"{what} failed: {json.dumps(res.get('error'), indent=1)}")
        if state == "Succeeded":
            return
        status = 202
    if status >= 400:
        sys.exit(f"{what} failed: {status}")


def parts_of(folder: pathlib.Path, replace: dict, skip=(".platform",)):
    parts = []
    for f in sorted(p for p in folder.rglob("*") if p.is_file() and p.name not in skip):
        text = f.read_text(encoding="utf-8")
        for k, v in replace.items():
            text = text.replace(k, v)
        parts.append({"path": f.relative_to(folder).as_posix(), "payload": base64.b64encode(text.encode()).decode(),
                      "payloadType": "InlineBase64"})
    return parts


def reports_folder(tok, ws, name="reports"):
    status, _, res = call(tok, "GET", f"{API}/workspaces/{ws}/folders")
    found = next((f for f in (res.get("value", []) if isinstance(res, dict) else [])
                  if f["displayName"] == name and not f.get("parentFolderId")), None)
    if found:
        return found["id"]
    st, _, res = call(tok, "POST", f"{API}/workspaces/{ws}/folders", {"displayName": name})
    if st >= 400:
        sys.exit(f"create folder failed: {res}")
    return res["id"]


def upsert(tok, ws, kind, name, parts, description, folder_id):
    status, _, res = call(tok, "GET", f"{API}/workspaces/{ws}/{kind}")
    existing = next((x for x in (res.get("value", []) if isinstance(res, dict) else []) if x["displayName"] == name), None)
    if existing:
        st, h, r = call(tok, "POST", f"{API}/workspaces/{ws}/{kind}/{existing['id']}/updateDefinition", {"definition": {"parts": parts}})
        wait(tok, st, h, f"update {name}")
        if existing.get("folderId") != folder_id:
            call(tok, "POST", f"{API}/workspaces/{ws}/items/{existing['id']}/move", {"targetFolderId": folder_id})
        print(f"updated {kind[:-1]} {name}")
        return existing["id"]
    st, h, r = call(tok, "POST", f"{API}/workspaces/{ws}/{kind}",
                    {"displayName": name, "description": description, "folderId": folder_id, "definition": {"parts": parts}})
    wait(tok, st, h, f"create {name}")
    status, _, res = call(tok, "GET", f"{API}/workspaces/{ws}/{kind}")
    item = next(x for x in res["value"] if x["displayName"] == name)
    print(f"created {kind[:-1]} {name}")
    return item["id"]


def sql_endpoint(tok, ws, prefix):
    """The workspace's SQL endpoint server, after refreshing every domain Lakehouse's metadata."""
    status, _, res = call(tok, "GET", f"{API}/workspaces/{ws}/lakehouses")
    lakehouses = [l for l in (res.get("value", []) if isinstance(res, dict) else [])
                  if l["displayName"].startswith(prefix + "_")]
    if not lakehouses:
        sys.exit(f"no {prefix}_* Lakehouses in this workspace - run the data pipelines first.")
    server = None
    for lh in lakehouses:
        props = (lh.get("properties") or {}).get("sqlEndpointProperties") or {}
        server = server or props.get("connectionString")
        if props.get("id"):
            st, h, _ = call(tok, "POST", f"{API}/workspaces/{ws}/sqlEndpoints/{props['id']}/refreshMetadata", {})
            wait(tok, st, h, f"refresh {lh['displayName']} SQL endpoint")
    if not server:
        sys.exit("the Lakehouses have no SQL endpoint yet - try again in a minute.")
    return server


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace-id", required=True)
    ap.add_argument("--lakehouse-prefix", default="lakeride")
    a = ap.parse_args()
    tok = token()
    replace = {"LAKELOGIC_FABRIC_SQL_ENDPOINT": sql_endpoint(tok, a.workspace_id, a.lakehouse_prefix)}
    folder_id = reports_folder(tok, a.workspace_id)
    model_ids = {}
    for folder in sorted(HERE.glob("*.SemanticModel")):
        name = json.loads((folder / ".platform").read_text(encoding="utf-8"))["metadata"]["displayName"]
        model_ids[folder.name] = upsert(tok, a.workspace_id, "semanticModels", name, parts_of(folder, replace),
                                        "LakeRide reference project. Synthetic data.", folder_id)
    for folder in sorted(HERE.glob("*.Report")):
        name = json.loads((folder / ".platform").read_text(encoding="utf-8"))["metadata"]["displayName"]
        ref = json.loads((folder / "definition.pbir").read_text(encoding="utf-8"))["datasetReference"]["byPath"]["path"]
        model_id = model_ids[pathlib.PurePosixPath(ref).name]
        parts = [p for p in parts_of(folder, {}) if p["path"] != "definition.pbir"]
        pbir = {"version": "4.0", "datasetReference": {"byConnection": {
            "connectionString": None, "pbiServiceModelId": None, "pbiModelVirtualServerName": "sobe_wowvirtualserver",
            "pbiModelDatabaseName": model_id, "name": "EntityDataSource", "connectionType": "pbiServiceXmlaStyleLive"}}}
        parts.append({"path": "definition.pbir", "payload": base64.b64encode(json.dumps(pbir).encode()).decode(),
                      "payloadType": "InlineBase64"})
        upsert(tok, a.workspace_id, "reports", name, parts, "LakeRide reference project. Synthetic data.", folder_id)


if __name__ == "__main__":
    main()
