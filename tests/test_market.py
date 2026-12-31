import base64, hashlib, io, json, os, shutil, tempfile, time, unittest, zipfile
from pathlib import Path
from unittest.mock import patch, Mock
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
import market
import manager as m
from test_sites import package

class Market(unittest.TestCase):
    def setUp(self):
        td=tempfile.TemporaryDirectory(dir=".")
        self.addCleanup(td.cleanup)
        self.root=Path(td.name).resolve()
        self.site=m.Manager(Mock(),self.root)
        self.key=Ed25519PrivateKey.generate()
        pub=self.key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)
        p=patch.object(market,"PUBLIC",base64.b64encode(pub))
        p.start()
        self.addCleanup(p.stop)
        self.raw=package([("demo",m.SAMPLE.read_bytes()),("rustsite.json",json.dumps(dict(
            entry="demo",version="1.1.0",app=dict(schema=1,id="demo",name="Demo",access="internal"))))])
        self.entry=dict(id="demo",version="1.1.0",minManager="3.0.0",size=len(self.raw),
                        url="https://github.com/test/demo/releases/download/v1.1.0/demo.zip",
                        sha256=hashlib.sha256(self.raw).hexdigest())
        self.doc=dict(schema=1,issued=int(time.time()),expires=int(time.time())+600,
                      apps=[self.entry],manager=dict(self.entry,id="rustsite",version="3.3.0"))
    def signed(self):
        sig=self.key.sign(json.dumps(self.doc,sort_keys=True,separators=(",",":")).encode())
        return json.dumps(dict(self.doc,signature=base64.b64encode(sig).decode())).encode()
    def test_check(self):
        self.site.records=lambda:iter([dict(domain="local",current=dict(app={"id":"demo"},version="1.0.0"))])
        with patch.object(market,"fetch",return_value=io.BytesIO(self.signed())):
            result=market.check(self.site,m,True)
            self.assertEqual([x["id"] for x in result["updates"]],["rustsite","demo"])
        path=self.root/"market.json"
        os.utime(path,(1,1))
        with patch.object(market,"fetch",return_value=io.BytesIO(self.signed().replace(b"3.3.0",b"9.9.9"))):
            self.assertEqual(market.check(self.site,m,True)["source"],"offline")
        path.unlink()
        self.doc["expires"]=1
        with patch.object(market,"fetch",return_value=io.BytesIO(self.signed())):
            self.assertEqual(market.check(self.site,m,True)["source"],"builtin")
    def test_package(self):
        (self.root/"market.json").write_bytes(self.signed())
        opts=dict(op="marketDownload",id="demo",sha256=self.entry["sha256"])
        with patch.object(market,"fetch",return_value=io.BytesIO(self.raw)):
            origin=market.install(self.site,m,opts)
            self.assertEqual(self.site.dispatch(dict(origin,op="appInspect"))["version"],"1.1.0")
        with patch.object(market,"fetch",return_value=io.BytesIO(bytes(len(self.raw)))):
            with self.assertRaises(m.Problem): market.install(self.site,m,opts)
        self.assertEqual(len(list((self.root/"uploads").iterdir())),1)
        with self.assertRaises(m.Problem): market.install(self.site,m,dict(opts,op="managerUpgrade",id="rustsite"))
    def test_switch(self):
        live=self.root/"plugin/rustsite"
        live.mkdir(parents=True)
        (live/"info.json").write_text(json.dumps({"versions":m.quick.MANAGER}))
        path=self.root/"update.zip"
        with zipfile.ZipFile(path,"w") as z:
            for name in market.FILES:
                data=(market.PLUGIN/name).read_bytes()
                if name in ("info.json","quick.py"):data=data.replace(m.quick.MANAGER.encode(),b"3.3.0")
                info=zipfile.ZipInfo("rustsite/"+name)
                info.external_attr=0o100600<<16
                z.writestr(info,data)
        with patch.object(market,"PLUGIN",live):
            with patch.object(market,"validate_plugin",side_effect=[None,ValueError()]):
                with self.assertRaises(ValueError):market.upgrade(path,self.doc["manager"],m)
            self.assertFalse((live/"manager.py").exists())
            result=market.upgrade(path,self.doc["manager"],m)
            self.assertTrue((self.root/result["backup"]/"info.json").exists())
            self.assertEqual(json.loads((live/"info.json").read_text())["versions"],"3.3.0")
