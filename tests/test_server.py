import io, json, sys, unittest, zipfile
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server

class FakeHandler(server.Handler):
    def __init__(self, path='/', body=b'', headers=None):
        self.path=path; self.rfile=io.BytesIO(body); self.wfile=io.BytesIO(); self.headers={'Host':'127.0.0.1:8765', **(headers or {})}
        self.client_address=('127.0.0.1',1234); self.response_headers={}; self.status=None
    def send_response(self,s): self.status=s
    def send_header(self,k,v): self.response_headers[k]=v
    def end_headers(self): pass
    def payload(self): return json.loads(self.wfile.getvalue())

class BriefReadyTests(unittest.TestCase):
    def test_confirmed_unclear_and_evidence(self):
        r=server.analyze_request('Build a website with product listings. Make it modern and deliver it by 30 June.')
        self.assertGreaterEqual(r['summary']['confirmed'],1)
        self.assertGreaterEqual(r['summary']['unclear'],1)
        self.assertTrue(all(x['evidence'] in 'Build a website with product listings. Make it modern and deliver it by 30 June.' for x in r['findings']))
        self.assertTrue(any(x['term']=='modern' for x in r['vague_terms']))
    def test_missing_fields_and_questions(self):
        r=server.analyze_request('Create a mobile application with login and search.')
        fields={x['field'] for x in r['missing_fields']}
        self.assertIn('Budget',fields); self.assertIn('Acceptance criteria',fields)
        self.assertTrue(r['questions'])
    def test_brief_does_not_invent_missing_values(self):
        r=server.analyze_request('Build a website with a contact form.')
        self.assertEqual(r['brief']['budget'],'To be confirmed')
        self.assertEqual(r['brief']['timeline'],'To be confirmed')
    def test_analysis_endpoint(self):
        body=json.dumps({'text':'Build a website with user login and search.'}).encode()
        h=FakeHandler('/api/analyze',body,{'Content-Length':str(len(body))})
        server.Handler.do_POST(h)
        self.assertEqual(h.status,200); self.assertIn('findings',h.payload())
    def test_analysis_rejects_short_input(self):
        body=json.dumps({'text':'short'}).encode(); h=FakeHandler('/api/analyze',body,{'Content-Length':str(len(body))})
        server.Handler.do_POST(h); self.assertEqual(h.status,400)
    def test_upload_limits(self):
        h=FakeHandler('/api/extract',b'',{'Content-Length':'0'})
        server.Handler.do_POST(h); self.assertIn(h.status,(400,413))
    def test_txt_extraction(self): self.assertEqual(server.extract_document('a.txt',b'hello'),'hello')
    def test_docx_extraction(self):
        b=io.BytesIO(); xml='<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Scope</w:t></w:r></w:p></w:body></w:document>'
        with zipfile.ZipFile(b,'w') as z: z.writestr('word/document.xml',xml)
        self.assertEqual(server.extract_document('a.docx',b.getvalue()),'Scope')
    def test_payment_feature_does_not_imply_budget(self):
        r=server.analyze_request('Build an e-commerce website with online payment and checkout.')
        self.assertTrue(any(x['field']=='Budget' for x in r['missing_fields']))
    def test_word_on_does_not_imply_deadline(self):
        r=server.analyze_request('Create a dashboard on mobile and desktop.')
        self.assertTrue(any(x['field']=='Deadline' for x in r['missing_fields']))
    def test_negative_constraint_is_preserved(self):
        r=server.analyze_request('The website must not include payment or login.')
        self.assertTrue(any(x['status']=='constraint' and 'not include' in x['evidence'] for x in r['findings']))
    def test_rejects_private_provider_host(self): self.assertFalse(server.public_endpoint('https://127.0.0.1/v1/chat/completions'))
    def test_rejects_http_provider(self): self.assertFalse(server.public_endpoint('http://example.com/v1/chat/completions'))
    def test_rejects_unknown_provider_host(self): self.assertFalse(server.public_endpoint('https://example.com/v1/chat/completions'))
    def test_security_headers_added(self):
        h=FakeHandler('/api/health'); server.Handler.do_GET(h)
        with patch.object(server.BaseHTTPRequestHandler, 'end_headers', lambda self: None):
            server.Handler.end_headers(h)
        for key in ['X-Content-Type-Options','X-Frame-Options','Referrer-Policy','Content-Security-Policy','Permissions-Policy']:
            self.assertIn(key,h.response_headers)
    def test_static_root_is_confined(self):
        h=FakeHandler('/../server.py'); server.Handler.do_GET(h); self.assertEqual(h.status,404)

if __name__=='__main__': unittest.main(verbosity=2)
