"""Local operator index administration. No source files or old collections are removed."""
import argparse
import json
from pathlib import Path
from backend import config
from backend.vector.chroma import index_lock, build_vector_store
from backend.vector.management import backup, digest, inventory, restore_new, retire, snapshot, validate_metadata


def build_new(client, name, plan):
    import hashlib
    if not isinstance(plan,list) or not plan:
        raise ValueError("Expected a nonempty document plan")
    validated=[]
    for row in plan:
        if set(row)-{"path","sha256","metadata"} or not {"path","sha256"} <= set(row):
            raise ValueError("Invalid document plan")
        path=Path(row["path"])
        if path.suffix.lower() not in config.ALLOWED_EXTENSIONS or hashlib.sha256(path.read_bytes()).hexdigest()!=row["sha256"]:
            raise ValueError("Source mismatch")
        validated.append((path,row["sha256"],validate_metadata(row.get("metadata",{}))))
    if len({path.name.casefold() for path,_,_ in validated})!=len(validated):
        raise ValueError("Duplicate logical document names")
    collection=client.create_collection(name,embedding_function=None)
    for path,sha,metadata in validated:
        build_vector_store(path,collection_name=name,metadata=metadata)
        if hashlib.sha256(path.read_bytes()).hexdigest()!=sha:
            raise ValueError("Source changed during build")
    rows=snapshot(collection)
    if not rows:
        raise ValueError("Empty built collection")
    documents=inventory(collection)
    if len(documents)!=len(validated):
        raise ValueError("Built document coverage differs")
    return {"collection":name,"sha256":digest(rows),"chunks":len(rows),"documents":documents,
            "sources":[{"filename":path.name,"sha256":sha,"metadata":metadata} for path,sha,metadata in validated],
            "activated":False}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action",choices=("inventory","backup","retire","restore","build"))
    parser.add_argument("--collection",required=True)
    parser.add_argument("--file",help="Backup output/input, or build plan JSON")
    parser.add_argument("--document-id")
    parser.add_argument("--apply",action="store_true",help="Required for retire/restore/build")
    args=parser.parse_args(argv)
    if args.action in {"retire","restore","build"} and not args.apply:
        print(json.dumps({"action":args.action,"collection":args.collection,"apply":False}))
        return 0
    if args.action!="inventory" and not args.file:
        parser.error("--file is required")
    import chromadb
    client=chromadb.PersistentClient(path=str(Path(config.PERSIST_DIR).resolve()))
    if args.action=="build":
        result=build_new(client,args.collection,json.loads(Path(args.file).read_bytes()))
        print(json.dumps(result,ensure_ascii=False,indent=2))
        return 0
    with index_lock(args.collection):
        if args.action=="restore":
            collection=restore_new(client,args.file,args.collection)
            result={"collection":collection.name,"chunks":collection.count(),"activated":False}
        else:
            collection=client.get_collection(args.collection,embedding_function=None)
            if args.action=="inventory":
                result=inventory(collection)
            elif args.action=="backup":
                record=backup(collection,args.file)
                result={"sha256":record["sha256"],"chunks":len(record["rows"])}
            else:
                result=retire(collection,args.document_id or "",args.file)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
