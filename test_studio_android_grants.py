"""Android's authenticated owner and independent same-device clients."""
import json
import os
import secrets
from unittest.mock import patch
import store
from test_access_token import Running


class DeviceGrants(Running):
    def test_only_managed_phone_owner_can_enable_review_scoped_keys(self):
        for r in ("A","B"):
            store.execute("project_create",dict(id="P"+r,name="Project "+r),"dashboard","Test")
            store.execute("review_create",dict(id=r,project="P"+r,name="Review "+r),"dashboard","Test")
        with patch.dict(os.environ,{"MARKZERO_PLATFORM":"android"}):
            local=self.serve()
            self.assertEqual(self.ask(local+"/api/connections_status",{},Origin=local)[0],403)
            root=secrets.token_urlsafe(32)
            base=self.serve(root)
            owner=dict(Origin=base,X_MarkZero_Token=root)
            self.assertEqual(self.ask(base+"/api/catalog",{})[0],401)
            code,body=self.ask(base+"/api/agent_access",{},**owner)
            self.assertEqual(code,200)
            self.assertNotIn(root.encode(),body)
            self.assertEqual(json.loads(body)["platform"],"android")
            self.assertNotIn("mcp",json.loads(body))
            grant=dict(review="A",role="suggest",name="Field agent",hours=1)
            self.assertEqual(self.ask(base+"/api/connections_issue",grant,Origin=base)[0],401)
            code,body=self.ask(base+"/api/connections_issue",grant,**owner)
            self.assertEqual(code,200)
            key=json.loads(body)
            headers=dict(Authorization="Bearer "+key["key"])
            self.assertEqual([v["id"] for v in json.loads(self.ask(base+"/api/catalog",{},**headers)[1])["reviews"]],["A"])
            self.assertEqual(self.ask(base+"/api/connections_status",{},Origin=base,**headers)[0],403)
            self.assertEqual(self.ask(base+"/api/connections_issue",grant,Origin=base,**headers)[0],403)
            self.assertEqual(self.ask(base+"/api/comment_create",dict(review="A",comment=dict(text="No")),**headers)[0],403)
            data=dict(review="A",steps=[dict(op="comment_create",args=dict(comment=dict(text="Check")))],request_id="device-test")
            code,body=self.ask(base+"/api/agent_preview",data,**headers)
            self.assertEqual(code,200)
            code,body=self.ask(base+"/api/agent_propose",dict(data,expected=json.loads(body)["expected"]),**headers)
            self.assertEqual(code,200)
            self.assertEqual(json.loads(body)["state"],"pending")
            code,body=self.ask(base+"/api/connections_inbox",{},**owner)
            self.assertEqual(len(json.loads(body)["items"]),1)
            self.assertNotIn(key["key"].encode(),body)
            self.assertEqual(self.ask(base+"/api/connections_revoke",dict(id=key["id"]),**owner)[0],200)
            self.assertEqual(self.ask(base+"/api/catalog",{},**headers)[0],401)
            self.assertEqual(self.ask(base+"/api/catalog",{},**owner)[0],200)
