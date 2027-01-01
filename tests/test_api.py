import os, tempfile, unittest, importlib, sys
from pathlib import Path
from fastapi.testclient import TestClient
class InvoicePilotTest(unittest.TestCase):

    def test_batch_invoice_rollback_and_finalization(self):
        c=self.client.post('/api/customers',json={'name':'Batch QA','email':'batch@example.invalid'}).json()['id']
        ids=[self.client.post('/api/invoices',json={'customer_id':c,'lines':[{'description':'Test','quantity':1,'unit_price_cents':100}]}).json()['id'] for _ in range(2)]
        changes=[{'id':ids[0],'expected':'draft','next':'sent'},{'id':ids[1],'expected':'paid','next':'sent'}]
        route='/api/invoices/batch-status'
        self.assertEqual(self.client.post(route,json={'changes':changes}).status_code,409)
        self.assertEqual(self.client.get(f'/api/invoices/{ids[0]}/events').json(),[])
        changes[1]['expected']='draft'
        self.assertEqual(self.client.post(route,json={'changes':changes}).json()['changed'],2)
        self.assertEqual(self.client.post(route,json={'changes':changes}).status_code,409)
        self.assertEqual(len(self.client.get(f'/api/invoices/{ids[0]}/events').json()),1)

    def test_transaction_rolls_back_on_failure(self):
        """An exception must never leave a partially written transaction."""
        from importlib import import_module
        db_module = import_module('main')
        with self.assertRaises(RuntimeError):
            with db_module.conn() as connection:
                connection.execute("INSERT INTO customers(name,email) VALUES ('Transient Customer','transient@example.com')")
                raise RuntimeError('simulate failed transaction')
        with db_module.conn() as connection:
            count = connection.execute("SELECT COUNT(*) FROM customers WHERE name LIKE 'Transient%'").fetchone()[0]
        self.assertEqual(count, 0)

    def test_invoice_status_change_audit_trail(self):
        customer=self.client.post('/api/customers',json={'name':'Audit Customer','email':'audit@example.com'}).json()['id']
        invoice=self.client.post('/api/invoices',json={
            'customer_id':customer,'lines':[{'description':'Audit item','quantity':1,'unit_price_cents':500}]
        }).json()['id']
        endpoint=f'/api/invoices/{invoice}/events'
        self.assertEqual(self.client.get(endpoint).json(),[])
        self.assertEqual(self.client.patch(f'/api/invoices/{invoice}/status',json={'status':'sent'}).status_code,200)
        self.assertEqual(self.client.patch(f'/api/invoices/{invoice}/status',json={'status':'paid'}).status_code,200)
        events=self.client.get(endpoint).json()
        self.assertEqual([(e['from_status'],e['to_status']) for e in events],
                         [('draft','sent'),('sent','paid')])
        self.assertEqual(self.client.patch(f'/api/invoices/{invoice}/status',json={'status':'draft'}).status_code,409)
        self.assertEqual(len(self.client.get(endpoint).json()),2)
        self.assertEqual(self.client.get('/api/invoices/999999/events').status_code,404)

    def test_csv_export_endpoint(self):
        response=self.client.get('/api/export/invoices.csv')
        self.assertEqual(response.status_code,200)
        self.assertIn('text/csv',response.headers['content-type'])
        self.assertEqual(response.headers['cache-control'],'no-store')
        self.assertIn('"id"',response.text)


    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory()
        os.environ['DATABASE_PATH']=str(Path(cls.tmp.name)/'test.db')
        sys.modules.pop('main',None)
        cls.client=TestClient(importlib.import_module('main').app)
    @classmethod
    def tearDownClass(cls): cls.tmp.cleanup()
    def test_totals_and_finalization(self):
        customer=self.client.post('/api/customers',json={'name':'Example','email':'invoice@example.com'})
        self.assertEqual(customer.status_code,201)
        i=self.client.post('/api/invoices',json={'customer_id':customer.json()['id'],'tax_percent':'20','lines':[{'description':'Design','quantity':2,'unit_price_cents':1250}]})
        self.assertEqual(i.status_code,201)
        self.assertEqual(i.json()['subtotal_cents'],2500)
        self.assertEqual(i.json()['tax_cents'],500)
        self.assertEqual(i.json()['total_cents'],3000)
        ident=i.json()['id']
        self.assertEqual(self.client.patch(f'/api/invoices/{ident}/status',json={'status':'paid'}).status_code,200)
        self.assertEqual(self.client.patch(f'/api/invoices/{ident}/status',json={'status':'draft'}).status_code,409)
    def test_bad_customer(self):
        self.assertEqual(self.client.post('/api/invoices',json={'customer_id':100000,'lines':[{'description':'A','quantity':1,'unit_price_cents':100}]}).status_code,404)
