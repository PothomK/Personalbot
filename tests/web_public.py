import json
import socket
import sqlite3
import sys
import tempfile
import unittest
from email.message import Message
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import public_http
import storage
import webtools as web
from project import Notice


def page(url, body=b"<title>Doc</title><main>official <b>body</b></main>", kind="text/html", chain=None):
    headers = Message()
    headers["Content-Type"] = kind
    return body, headers, chain or [url], False


class PublicTests(unittest.TestCase):
    url = "https://docs.python.org/3/library/unittest.html"

    def test_dns(self):
        for host in ("127.0.0.1", "::1", "10.0.0.4", "169.254.169.254", "224.0.0.1", "64:ff9b::7f00:1", "::ffff:127.0.0.1"):
            reply = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (h, 80)) for h in ("1.1.1.1", host)]
            with self.subTest(host=host), patch.object(socket, "getaddrinfo", return_value=reply), self.assertRaises(Notice):
                public_http.public_addresses("mixed.example", 80)
        for url in ("file:///C:/data", "http://user@host.test", "https://localhost", "http://foo.local/x", "http://public.test\\@private.test"):
            with self.subTest(url=url), self.assertRaises(Notice):
                public_http.split_public_url(url)

    def test_signatures_and_redirects(self):
        signed = self.url + "?X-Amz-Signature=example-secret"
        with patch.object(public_http, "get", return_value=page(self.url, chain=[self.url, signed])) as get:
            result = web._read(self.url)
            self.assertEqual(get.call_count, 1)
            self.assertNotIn("example-secret", json.dumps(result))
            self.assertEqual(result["sources"][0]["method"], "本机")
        self.assertNotIn("example-secret", web.redact_links(json.dumps({"url": signed})))
        with patch.object(public_http, "get", side_effect=Notice("已阻止")) as get, self.assertRaises(Notice):
            web._read(self.url)
        self.assertEqual(get.call_count, 1)

    def test_document_anchors(self):
        anchored = self.url + "#unittest.TestCase"
        self.assertEqual(web.redact_links(anchored), anchored)
        token = self.url + "#access_token=opaque"
        self.assertNotIn("opaque", web.redact_links(token))
        with patch.object(public_http, "get", return_value=page(self.url)) as get:
            source = web._read(anchored)["sources"][0]
            self.assertEqual(source["method"], "本机")
            self.assertEqual(source["url"], anchored)
            self.assertEqual(get.call_count, 1)
            self.assertEqual(get.call_args.args[0].split("#", 1)[0], self.url)
        with patch.object(public_http, "get", return_value=page(self.url)) as get:
            source = web._read(token)["sources"][0]
            self.assertNotIn("opaque", json.dumps(source))
            self.assertEqual(get.call_count, 1)

    def test_source_aware_approval(self):
        with sqlite3.connect(":memory:") as c:
            c.row_factory = sqlite3.Row
            c.executescript("""create table topics(id integer,root text); insert into topics values(8,null);
                create table channel_topics(topic integer,instance integer,chat text);
                create table memory_pages(owner text,area text,body text);
                create table turns(id integer,topic integer,source_root text,events text,question text);
                create table attachments(turn integer); create table prefs(text text);
                insert into turns values(1,8,null,'[]','比较 Rust 的异步库');""")
            scope = SimpleNamespace(root=None, tid=8)
            query = "Rust Tokio serde async documentation"
            def approve():
                context = web._local_context(c, scope, "可以说明用法吗", [])
                return web._needs_approval("web_search", query, "可以说明用法吗", [], context)
            self.assertFalse(approve())
            c.execute("insert into attachments values(1)")
            self.assertTrue(approve())
            c.execute("delete from attachments")
            c.execute("update turns set source_root='C:/old-workspace'")
            self.assertTrue(approve())
            c.execute("update turns set source_root=null,events='[{\"tool\":\"run_terminal\"}]'")
            self.assertTrue(approve())
            c.execute("update turns set events='[]', question='Traceback (most recent call last):'")
            self.assertTrue(approve())
        self.assertFalse(web._needs_approval("web_search","site:docs.python.org unittest",
                         "请搜索 site:docs.python.org unittest", [], True))
        self.assertFalse(web._needs_approval("web_search","Tokio serde docs",
                         "想知道 Rust 的 Tokio 和 serde 官方文档怎么说", [], True))
        self.assertTrue(web._needs_approval("web_search","AcmeSecret serde docs",
                        "想知道 Rust 的 Tokio 和 serde 官方文档怎么说", [], True))

    def test_local_reader(self):
        with patch.object(public_http, "get", return_value=page(self.url)) as get:
            result = web._read(self.url)
            self.assertEqual(result["kind"], "body")
            self.assertEqual(result["sources"][0]["method"], "本机")
            self.assertEqual(result["sources"][0]["excerpt"], "official body")
            self.assertEqual(result["sources"][0]["url"], self.url)
            get.assert_called_once_with(self.url, truncate=True)
        with patch.object(public_http, "get", return_value=page(self.url, b"image", "image/png")) as get:
            self.assertEqual(web._read(self.url)["kind"], "image")
            get.assert_called_once_with(self.url, truncate=True)
        with patch.object(public_http, "get", return_value=page(self.url, b"<main></main>")) as get:
            with self.assertRaises(Notice):
                web._read(self.url)
            get.assert_called_once_with(self.url, truncate=True)

    def test_search_evidence(self):
        data = b"<rss><channel><item><link>https://www.python.org</link><title>Python</title><description>Sample</description></item></channel></rss>"
        with patch.object(public_http, "get", return_value=page(self.url, data)) as get:
            result = web._search(web.DEFAULTS, "python")
            self.assertEqual(result["kind"], "snippet")
            get.assert_called_once_with("https://www.bing.com/search?format=rss&q=python")
            self.assertEqual(result["sources"][0], dict(url="https://www.python.org", title="Python", excerpt="Sample", method="Bing RSS"))
        discovered = [{"tool": "web_search", "status": "done", "web": result}]
        self.assertFalse(web._needs_approval("web_read", "https://www.python.org", "", discovered))
        self.assertTrue(web._needs_approval("web_read", "https://www.python.org/?payload=foo", "", discovered))
        self.assertTrue(web._needs_approval("web_read", self.url, "", []))
        self.assertFalse(web._needs_approval("web_search", "Python 3.12 unittest", "", []))
        for term in ("private-content", "C:\\source\\log", "const holder = key;", "Traceback most recent call"):
            self.assertTrue(web._needs_approval("web_search", term, "", []))

    def test_brave_search(self):
        key = "fixture-secret"
        data = {"web":{"results":[{"url":self.url,"title":"Python","description":"Sample "+key}]}}
        config = dict(web.DEFAULTS, provider="brave", brave_saved=True)
        with patch.object(web.provider, "key", return_value=key) as vault, \
             patch.object(public_http, "get", return_value=page(self.url,json.dumps(data).encode())) as get:
            result = web._search(config,"python")
            vault.assert_called_once_with("Personalbot/Web/brave")
            get.assert_called_once_with("https://api.search.brave.com/res/v1/web/search?count=5&q=python",
                                        headers={"X-Subscription-Token":key}, allow_redirects=False)
        self.assertEqual(result["sources"][0]["method"],"Brave Search")
        self.assertNotIn(key,json.dumps(result))

    def test_web_settings_upgrade(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(storage,"DATA",Path(tmp)), \
             patch.object(web.provider,"key") as read_key, patch.object(web.provider,"put_key") as write_key, \
             patch.object(web.provider.vault,"CredDeleteW") as delete_key:
            storage.initialize()
            self.assertEqual(web.dispatch("web_config",{}),{"enabled":False,"provider":"bing","brave_saved":False})
            legacy_events = json.dumps([{"tool":"web_read","status":"done","web":{"kind":"body","sources":[{
                "url":self.url,"method":"Jina Reader","excerpt":"historical document body"}]}}])
            with storage.db() as c:
                tid = c.execute("select id from topics").fetchone()[0]
                turn = c.execute("insert into turns(topic,question,events,status) values(?,?,?,'done')",
                                 (tid, "已保存的资料", legacy_events)).lastrowid
            for old, enabled, saved in (("duckduckgo",True,True),("brave",True,True),("bing",False,False)):
                with self.subTest(old=old):
                    with storage.db() as c:
                        cfg = dict(provider=old,enabled=enabled,brave_saved=saved,jina=True,jina_saved=True)
                        c.execute("insert or replace into settings values('web_v3',?)",(json.dumps(cfg),))
                    storage.initialize()
                    expected = dict(provider="bing" if old=="duckduckgo" else old,enabled=enabled,brave_saved=saved)
                    self.assertEqual(web.dispatch("web_config",{}),expected)
                    with storage.db() as c:
                        persisted = c.execute("select value from settings where name='web_v3'").fetchone()[0]
                        self.assertEqual(json.loads(persisted), expected)
                        self.assertEqual(c.execute("select events from turns where id=?",(turn,)).fetchone()[0],legacy_events)
            for removed in ("duckduckgo","jina"):
                with self.subTest(removed=removed), self.assertRaises(Notice):
                    web.dispatch("web_save",{"enabled":True,"provider":removed})
            read_key.assert_not_called()
            write_key.assert_not_called()
            delete_key.assert_not_called()


if __name__ == "__main__":
    unittest.main()
