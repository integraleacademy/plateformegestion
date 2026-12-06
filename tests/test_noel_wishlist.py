import os
import tempfile
import unittest
from unittest.mock import patch
from flask import Flask, session
from services.noel_wishlist import install_noel

class NoelTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.app=Flask(__name__, template_folder="../templates")
        self.app.secret_key="test-key"
        self.app.testing=True
        install_noel(self.app,self.temp.name,lambda: bool(session.get("admin")))
        self.owner=self.app.test_client()
        self.a=self.app.test_client()
        self.b=self.app.test_client()
        self.headers={"X-Noel-Request":"1"}
        self.env=patch.dict(os.environ,{"ADMIN_USER":"owner","ADMIN_PASSWORD":"test-password","RENDER":"false"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(self.temp.cleanup)
        self.assertEqual(self.owner.post("/noel/gestion/connexion",json={"username":"owner","password":"test-password"},headers=self.headers).status_code,200)
        import sqlite3
        with sqlite3.connect(os.path.join(self.temp.name,"noel-2026","wishlist.sqlite3")) as conn:
            invite=conn.execute("SELECT value FROM settings WHERE key='invite'").fetchone()[0]
        self.invite=invite
        for client in (self.a,self.b):
            self.assertEqual(client.post("/noel/invitation",json={"token":invite},headers=self.headers).status_code,200)
    def post(self,client,payload):
        return client.post("/noel/reservation",json=payload,headers=self.headers)
    def test_owner_never_gets_state_and_full_conflicts(self):
        self.assertEqual(self.post(self.a,{"id":"toast","name":"SecretDonor","mode":"full"}).status_code,200)
        self.assertEqual(self.post(self.b,{"id":"toast","name":"Other","mode":"full"}).status_code,409)
        self.assertIn(b"SecretDonor",self.b.get("/noel/famille").data)
        for path in ("/noel","/noel/famille","/noel/gestion"):
            result=self.owner.get(path)
            self.assertEqual(result.status_code,200)
            self.assertNotIn(b"SecretDonor",result.data)
            self.assertNotIn("Déjà réservé".encode(),result.data)
        self.assertEqual(self.owner.post("/noel/invitation",json={"token":self.invite},headers=self.headers).status_code,403)
        self.assertEqual(self.post(self.owner,{"id":"toast","action":"cancel"}).status_code,403)
        self.assertEqual(self.post(self.b,{"id":"toast","action":"cancel"}).status_code,200)
        self.assertEqual(self.post(self.b,{"id":"toast","name":"Other","mode":"full"}).status_code,409)
        self.assertEqual(self.post(self.a,{"id":"toast","action":"cancel"}).status_code,200)
        self.assertEqual(self.post(self.b,{"id":"toast","name":"Other","mode":"full"}).status_code,200)
    def test_group_and_platform_admin(self):
        self.assertEqual(self.post(self.a,{"id":"robot","name":"One","mode":"group","amount":50000}).status_code,200)
        self.assertEqual(self.post(self.b,{"id":"robot","name":"Two","mode":"group","amount":10000}).status_code,409)
        self.assertEqual(self.post(self.b,{"id":"robot","name":"Two","mode":"group","amount":9999}).status_code,200)
        observer=self.app.test_client()
        self.assertEqual(observer.post("/noel/invitation",json={"token":self.invite},headers=self.headers).status_code,200)
        self.assertIn("Déjà réservé".encode(),observer.get("/noel/famille").data)
        with self.b.session_transaction() as s:s["admin"]=True
        self.assertNotIn("Déjà réservé".encode(),self.b.get("/noel/famille").data)
        self.assertEqual(self.post(self.b,{"id":"robot","action":"cancel"}).status_code,403)
    def test_anonymous(self):
        anonymous=self.app.test_client()
        self.assertNotIn(b"Je l",anonymous.get("/noel").data)
        self.assertEqual(self.post(anonymous,{"id":"robot","name":"Fake","mode":"full"}).status_code,403)
        self.assertEqual(anonymous.post("/noel/invitation",json={"token":"bad"},headers=self.headers).status_code,403)
        self.assertEqual(self.a.post("/noel/reservation",json={"id":"toast","name":"Bad","mode":"full"}).status_code,403)
    def test_shared_link_and_safe_preview(self):
        with patch.dict(os.environ, {"NOEL_FAMILY_INVITE":"configured-family-test"}):
            newcomer=self.app.test_client()
            self.assertEqual(newcomer.post("/noel/invitation",json={"token":"configured-family-test"},headers=self.headers).status_code,200)
            family=newcomer.get("/noel/famille")
            self.assertIn("Je réserve ce cadeau".encode(),family.data)
            self.assertIn("Confirmer ma réservation".encode(),family.data)
            self.assertEqual(self.post(newcomer,{"id":"toast","name":"SecretDonor","mode":"full"}).status_code,200)
            self.assertNotIn(b"SecretDonor",newcomer.get("/noel").data)
            self.assertNotIn(b"SecretDonor",self.owner.get("/noel/famille").data)
            self.assertNotIn(b"configured-family-test",newcomer.get("/noel").data)
        import json
        with open("services/noel_catalogue.json",encoding="utf-8") as f: catalogue=json.load(f)
        self.assertGreaterEqual(len(catalogue),22)
        self.assertEqual(len({g['id'] for g in catalogue}),len(catalogue))
        self.assertTrue({'fermob-balad-orange','fermob-alto-orange','hippo-saint-tropez','classy-orange'}.issubset({g['id'] for g in catalogue}))
        self.assertTrue(all(g.get("image") and (g.get("price") or g.get("price_label")) for g in catalogue))
    def test_new_garden_gifts_are_reservable_and_private(self):
        for gift in ("fermob-balad-orange","fermob-alto-orange","hippo-saint-tropez","classy-orange"):
            self.assertEqual(self.post(self.a,{"id":gift,"name":"GardenSecret","mode":"full"}).status_code,200)
            self.assertEqual(self.post(self.b,{"id":gift,"name":"Other","mode":"full"}).status_code,409)
        self.assertIn(b"GardenSecret",self.b.get("/noel/famille").data)
        self.assertNotIn(b"GardenSecret",self.owner.get("/noel").data)
        self.assertNotIn(b"GardenSecret",self.owner.get("/noel/famille").data)
    def test_owner_can_edit_without_status(self):
        self.assertEqual(self.owner.post("/noel/gestion/cadeau",headers=self.headers,json={"id":"","title":"New gift","brand":"Brand","note":"","category":"Cuisine","url":"https://example.com/","price":1500,"group":False}).status_code,200)
        self.assertIn(b"New gift",self.owner.get("/noel").data)
        self.assertIn(b"New gift",self.a.get("/noel/famille").data)

if __name__=="__main__":
    unittest.main()
