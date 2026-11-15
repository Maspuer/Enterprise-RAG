"""Explicit admin primitives; keep original collections and immutable rollback snapshots."""
from datetime import date
import hashlib
import json
from pathlib import Path
import re


def validate_metadata(value):
    allowed = {"product", "model", "version", "effective_date"}
    if not isinstance(value, dict) or set(value) - allowed:
        raise ValueError("Unknown document metadata")
    result = {}
    for key, text in value.items():
        if not isinstance(text, str) or not text.strip() or len(text) > 128:
            raise ValueError("Invalid document metadata")
        result[key] = text.strip()
    if "effective_date" in result:
        if date.fromisoformat(result["effective_date"]).isoformat() != result["effective_date"]:
            raise ValueError("Invalid effective date")
    return result


def snapshot(collection, document_id=None):
    kwargs = {"include": ["documents", "metadatas", "embeddings"]}
    if document_id:
        kwargs["where"] = {"document_id": document_id}
    data = collection.get(**kwargs)
    rows = []
    for cid, text, metadata, vector in zip(data["ids"], data["documents"], data["metadatas"], data["embeddings"]):
        rows.append({"id":cid,"text":text,"metadata":metadata,
                     "embedding":vector.tolist() if hasattr(vector,"tolist") else list(vector)})
    return sorted(rows,key=lambda row:row["id"])


def digest(rows):
    return hashlib.sha256(json.dumps(rows,sort_keys=True,ensure_ascii=False,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def backup(collection, destination, document_id=None):
    rows = snapshot(collection,document_id)
    if not rows:
        raise ValueError("Nothing to back up")
    settings={"metadata":collection.metadata,
              "configuration":{key:value for key,value in collection.configuration.items()
                               if key in ("hnsw","spann") and value is not None}}
    record={"schema_version":1,"collection":collection.name,"rows":rows,"sha256":digest(rows),
            "settings":settings,"settings_sha256":digest(settings)}
    with Path(destination).open("x",encoding="utf-8") as stream:
        json.dump(record,stream,ensure_ascii=False,indent=2,allow_nan=False)
    # Re-read before any destructive index change.
    load_backup(destination)
    return record


def load_backup(path):
    record=json.loads(Path(path).read_bytes())
    if (record.get("schema_version")!=1 or not isinstance(record.get("rows"),list) or not record["rows"]
            or record.get("sha256")!=digest(record["rows"])
            or record.get("settings_sha256")!=digest(record.get("settings"))):
        raise ValueError("Invalid backup fingerprint")
    if len({r["id"] for r in record["rows"]})!=len(record["rows"]):
        raise ValueError("Duplicate backup IDs")
    return record


def upsert_rows(collection, rows):
    collection.upsert(ids=[r["id"] for r in rows],documents=[r["text"] for r in rows],
                      metadatas=[r["metadata"] for r in rows],embeddings=[r["embedding"] for r in rows])


def retire(collection, document_id, backup_path):
    if not re.fullmatch(r"[0-9a-f]{24}",document_id):
        raise ValueError("Invalid document ID")
    saved=backup(collection,backup_path,document_id)
    try:
        collection.delete(ids=[row["id"] for row in saved["rows"]])
        if snapshot(collection,document_id):
            raise RuntimeError("Retirement incomplete")
    except Exception:
        upsert_rows(collection,saved["rows"])
        raise
    return {"document_id":document_id,"removed_chunks":len(saved["rows"]),"backup_sha256":saved["sha256"]}


def restore_new(client, backup_path, name):
    record=load_backup(backup_path)
    # create_collection (not get_or_create) refuses any existing target.
    settings=record["settings"]
    collection=client.create_collection(name,embedding_function=None,metadata=settings["metadata"],
                                        configuration=settings["configuration"])
    upsert_rows(collection,record["rows"])
    if digest(snapshot(collection))!=record["sha256"]:
        raise RuntimeError("Restored snapshot differs")
    return collection


def inventory(collection):
    documents={}
    for row in snapshot(collection):
        meta=row["metadata"] or {}
        key=meta.get("document_id","unknown")
        item=documents.setdefault(key,{"document_id":key,"source":meta.get("source"),"chunks":0,"revisions":set(),
                                     "metadata":{k:meta[k] for k in ("product","model","version","effective_date") if k in meta}})
        item["chunks"]+=1
        item["revisions"].add(meta.get("revision","unknown"))
    return [{**item,"revisions":sorted(item["revisions"])} for _,item in sorted(documents.items())]
