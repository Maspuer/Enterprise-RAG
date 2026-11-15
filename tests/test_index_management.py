import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from uuid import uuid4
import chromadb
from chromadb.config import Settings
from backend.vector.management import backup, digest, inventory, restore_new, retire, snapshot, validate_metadata
from scripts.manage_index import build_new


class IndexManagementTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.client=chromadb.EphemeralClient(Settings(anonymized_telemetry=False))
        self.name="mgmt-"+uuid4().hex
        self.collection=self.client.create_collection(self.name,embedding_function=None,
            configuration={"hnsw":{"space":"cosine"}},metadata={"purpose":"test"})
        self.addCleanup(self.client.delete_collection,self.name)
        self.doc="a"*24
        self.collection.add(ids=["c1","c2"],documents=["condition","answer"],embeddings=[[1.,0.],[0.,1.]],
            metadatas=[{"document_id":self.doc,"revision":"v1","source":"a.pdf","model":"X1"},
                       {"document_id":"b"*24,"revision":"v1","source":"b.pdf"}])

    def test_backup_restore_new_collection_and_refuse_overwrite(self):
        path=Path(self.tmp.name)/"backup.json"
        original=snapshot(self.collection)
        backup(self.collection,path)
        new_name="restore-"+uuid4().hex
        restored=restore_new(self.client,path,new_name)
        self.addCleanup(self.client.delete_collection,new_name)
        self.assertEqual(digest(snapshot(restored)),digest(original))
        self.assertEqual(restored.configuration["hnsw"]["space"],"cosine")
        self.assertEqual(restored.metadata,self.collection.metadata)
        self.assertEqual(snapshot(self.collection),original)
        with self.assertRaises(Exception):
            restore_new(self.client,path,self.name)
        with self.assertRaises(FileExistsError):
            backup(self.collection,path)
        self.assertEqual(snapshot(self.collection),original)

    def test_retirement_preserves_other_documents_and_backup(self):
        path=Path(self.tmp.name)/"retire.json"
        result=retire(self.collection,self.doc,path)
        self.assertEqual(result["removed_chunks"],1)
        self.assertEqual(self.collection.get()["ids"],["c2"])
        self.assertEqual(json.loads(path.read_bytes())["rows"][0]["id"],"c1")

    def test_partial_retirement_failure_restores_old_vectors(self):
        original=snapshot(self.collection)
        delete=self.collection.delete
        def fail(*args,**kwargs):
            delete(*args,**kwargs)
            raise RuntimeError("injected")
        with patch.object(self.collection,"delete",side_effect=fail),self.assertRaises(RuntimeError):
            retire(self.collection,self.doc,Path(self.tmp.name)/"retire.json")
        self.assertEqual(snapshot(self.collection),original)

    def test_corrupt_backup_rejected_before_target_creation(self):
        path=Path(self.tmp.name)/"backup.json"
        backup(self.collection,path)
        record=json.loads(path.read_bytes())
        record["rows"][0]["text"]="changed"
        path.write_text(json.dumps(record),encoding="utf-8")
        with self.assertRaises(ValueError):
            restore_new(self.client,path,"corrupt-target")
        self.assertNotIn("corrupt-target",[c.name for c in self.client.list_collections()])

    def test_metadata_validation_and_inventory(self):
        self.assertEqual(validate_metadata({"model":" X1 ","effective_date":"2026-10-21"})["model"],"X1")
        for value in ({"model":1},{"permission":"admin"},{"effective_date":"yesterday"},{"model":""}):
            with self.subTest(value=value),self.assertRaises(ValueError):
                validate_metadata(value)
        report=inventory(self.collection)
        self.assertEqual(report[0]["metadata"],{"model":"X1"})
        self.assertNotIn("embedding",json.dumps(report))
        self.assertNotIn("condition",json.dumps(report))

    def test_failed_new_build_never_changes_active_old_collection(self):
        source=Path(self.tmp.name)/"source.pdf"
        source.write_bytes(b"local fixture")
        plan=[{"path":str(source),"sha256":hashlib.sha256(source.read_bytes()).hexdigest(),"metadata":{"version":"v2"}}]
        name="new-"+uuid4().hex
        original=snapshot(self.collection)
        with patch("scripts.manage_index.build_vector_store",side_effect=RuntimeError("interrupted")),self.assertRaises(RuntimeError):
            build_new(self.client,name,plan)
        self.addCleanup(self.client.delete_collection,name)
        self.assertEqual(snapshot(self.collection),original)
        self.assertEqual(self.client.get_collection(name).count(),0)
