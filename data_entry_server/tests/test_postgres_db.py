import os
import unittest
from unittest import mock

import psycopg

import data_entry_db_postgres as db


class PostgresDbTest(unittest.TestCase):
    """Unit tests of the PostgreSQL backend: the connection pool is replaced by a mock."""

    def setUp(self):
        self.pool = mock.MagicMock()
        self.conn = self.pool.connection.return_value.__enter__.return_value
        self.result = self.conn.execute.return_value
        patcher = mock.patch.object(db, 'get_pool', return_value=self.pool)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_create_requires_an_id(self):
        response = db.create_document({'data': []})
        self.assertEqual(400, response['response_status'])
        self.conn.execute.assert_not_called()

    def test_create(self):
        self.result.rowcount = 1
        document = {'_id': '01_09506000134352', 'data': [{'b': 1, 'a': 2}]}
        response = db.create_document(document)
        self.assertEqual(201, response['response_status'])
        sql, params = self.conn.execute.call_args.args
        self.assertIn('INSERT INTO gs1resolver', sql)
        self.assertEqual('01_09506000134352', params[0])
        self.assertEqual(document, params[1].obj)

    def test_create_existing_document_is_a_conflict(self):
        self.result.rowcount = 0
        response = db.create_document({'_id': '01_09506000134352'})
        self.assertEqual(409, response['response_status'])
        self.assertIn('01_09506000134352', response['error'])

    def test_create_invalid_data(self):
        self.conn.execute.side_effect = psycopg.errors.DataError('bad value')
        self.assertEqual(400, db.create_document({'_id': 'x'})['response_status'])

    def test_create_database_error(self):
        self.conn.execute.side_effect = psycopg.OperationalError('connection lost')
        response = db.create_document({'_id': 'x'})
        self.assertEqual(500, response['response_status'])
        # this fork: a fixed text, the exception to the log (finding U-006, Documentation/adr/0050-error-answers.md)
        self.assertEqual(db.DATABASE_ERROR, response['error'])
        self.assertNotIn('connection lost', response['error'])

    def test_read_converts_the_external_id(self):
        self.result.fetchone.return_value = ({'_id': '01_09506000134352'},)
        response = db.read_document('/01/09506000134352')
        self.assertEqual({'response_status': 200, 'data': {'_id': '01_09506000134352'}}, response)
        self.assertEqual(('01_09506000134352',), self.conn.execute.call_args.args[1])

    def test_read_not_found(self):
        self.result.fetchone.return_value = None
        response = db.read_document('01_09506000134352')
        self.assertEqual(404, response['response_status'])
        self.assertIn('/01/09506000134352', response['error'])

    def test_read_database_error(self):
        self.conn.execute.side_effect = psycopg.OperationalError('connection lost')
        self.assertEqual(500, db.read_document('01_1')['response_status'])

    def test_read_index(self):
        self.conn.execute.return_value = [('01_1',), ('8004_2',)]
        self.assertEqual({'response_status': 200, 'data': ['01_1', '8004_2']}, db.read_index())

    def test_read_index_empty(self):
        self.conn.execute.return_value = []
        self.assertEqual(404, db.read_index()['response_status'])

    def test_read_index_database_error(self):
        self.conn.execute.side_effect = psycopg.OperationalError('connection lost')
        self.assertEqual(500, db.read_index()['response_status'])

    # this fork writes only while the stored document is still the one read (ADR 0023, ADR 0027; finding F-009):
    # write_document_if_unchanged() instead of the official update_document()
    def test_write_if_unchanged(self):
        self.result.rowcount = 1
        document, read = {'_id': '01_1', 'data': [{'b': 2}]}, {'_id': '01_1', 'data': [{'a': 1}]}
        self.assertEqual(200, db.write_document_if_unchanged(document, read)['response_status'])
        sql, params = self.conn.execute.call_args.args
        self.assertIn('UPDATE gs1resolver', sql)
        self.assertEqual(document, params[0].obj)
        self.assertEqual('01_1', params[1])
        self.assertEqual('{"_id": "01_1", "data": [{"a": 1}]}', params[2])

    def test_write_if_unchanged_changed_meanwhile(self):
        self.result.rowcount = 0
        self.assertEqual(409, db.write_document_if_unchanged({'_id': '01_1', 'data': [1]}, {'_id': '01_1'})['response_status'])

    def test_write_if_unchanged_without_records_deletes(self):
        self.result.rowcount = 1
        self.assertEqual(200, db.write_document_if_unchanged({'_id': '01_1', 'data': []}, {'_id': '01_1'})['response_status'])
        self.assertIn('DELETE FROM gs1resolver', self.conn.execute.call_args.args[0])

    def test_write_if_unchanged_database_error(self):
        self.conn.execute.side_effect = psycopg.OperationalError('connection lost')
        response = db.write_document_if_unchanged({'_id': '01_1', 'data': [1]}, {'_id': '01_1'})
        self.assertEqual(500, response['response_status'])
        self.assertEqual(db.DATABASE_ERROR, response['error'])

    def test_read_all_documents(self):
        self.conn.execute.return_value = [({'_id': '01_1'},), ({'_id': '01_2'},)]
        self.assertEqual([{'_id': '01_1'}, {'_id': '01_2'}], db.read_all_documents()['data'])

    def test_delete_converts_the_external_id(self):
        self.result.rowcount = 1
        self.assertEqual(200, db.delete_document('/01/1')['response_status'])
        self.assertEqual(('01_1',), self.conn.execute.call_args.args[1])

    def test_delete_not_found(self):
        self.result.rowcount = 0
        self.assertEqual(404, db.delete_document('/01/1')['response_status'])

    def test_delete_database_error(self):
        self.conn.execute.side_effect = psycopg.OperationalError('connection lost')
        self.assertEqual(500, db.delete_document('/01/1')['response_status'])


@unittest.skipUnless(os.getenv('TEST_DATABASE_URL'),
                     'set TEST_DATABASE_URL to a throwaway PostgreSQL database to run these tests')
class PostgresDbLiveTest(unittest.TestCase):
    """Runs the PostgreSQL backend against a real database. Only rows with an id starting '01_unittest' are touched."""

    @classmethod
    def setUpClass(cls):
        import postgres_db_init
        cls.postgres_db_init = postgres_db_init
        with mock.patch.dict(os.environ, {'DATABASE_URL': os.environ['TEST_DATABASE_URL']}):
            postgres_db_init.init_postgres()
            # Starting the second server must not fail on the existing table
            postgres_db_init.init_postgres()

    @classmethod
    def tearDownClass(cls):
        cls.postgres_db_init.get_pool().close()

    def setUp(self):
        self.addCleanup(db.delete_document, '01_unittest1')

    def test_crud_cycle(self):
        document = {'_id': '01_unittest1', 'defaultLinktype': 'gs1:pip', 'data': [{'z': 1, 'a': 2, 'm': {'y': 1, 'b': 2}}]}
        self.assertEqual(201, db.create_document(document)['response_status'])
        self.assertEqual(409, db.create_document(document)['response_status'])

        # The external form of the id is accepted as well as the internal one
        self.assertEqual(document, db.read_document('/01/unittest1')['data'])
        read = db.read_document('01_unittest1')
        self.assertEqual(200, read['response_status'])
        self.assertEqual(document, read['data'])
        # The key order of the document is preserved
        self.assertEqual(['z', 'a', 'm'], list(read['data']['data'][0]))
        self.assertEqual(['y', 'b'], list(read['data']['data'][0]['m']))

        self.assertIn('01_unittest1', db.read_index()['data'])

        changed = {**document, 'defaultLinktype': 'gs1:certificationInfo'}
        self.assertEqual(200, db.write_document_if_unchanged(changed, read['data'])['response_status'])
        self.assertEqual('gs1:certificationInfo', db.read_document('01_unittest1')['data']['defaultLinktype'])
        # a write from the document read before: refused, the other write kept (finding F-009)
        self.assertEqual(409, db.write_document_if_unchanged(document, read['data'])['response_status'])
        self.assertEqual('gs1:certificationInfo', db.read_document('01_unittest1')['data']['defaultLinktype'])

        self.assertEqual(200, db.delete_document('01_unittest1')['response_status'])
        self.assertEqual(404, db.read_document('01_unittest1')['response_status'])
        self.assertEqual(404, db.delete_document('01_unittest1')['response_status'])

    def test_write_missing_document(self):
        self.assertEqual(409, db.write_document_if_unchanged({'_id': '01_unittestmissing', 'data': [1]},
                                                             {'_id': '01_unittestmissing'})['response_status'])

    def test_non_ascii_and_nul_characters(self):
        document = {'_id': '01_unittest1', 'itemDescription': 'Crème brûlée \u0000 🍮'}
        self.assertEqual(201, db.create_document(document)['response_status'])
        self.assertEqual(document, db.read_document('01_unittest1')['data'])


if __name__ == '__main__':
    unittest.main()
