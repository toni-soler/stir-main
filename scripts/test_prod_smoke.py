"""The production post-deploy check never writes: deploy.py --prod runs prod_smoke.py, which only sends GETs and
signs no one in, and the writing smoke.py refuses to run on a production host.

Run directly: python scripts/test_prod_smoke.py
"""
import ast
import pathlib
import unittest

SCRIPTS = pathlib.Path(__file__).resolve().parent


class ProdSmoke(unittest.TestCase):
    def test_deploy_runs_the_read_only_check_in_production(self):
        deploy = (SCRIPTS / 'deploy.py').read_text(encoding='utf-8')
        self.assertIn("check = 'scripts/prod_smoke.py' if PROD else 'scripts/smoke.py'", deploy)

    def test_prod_smoke_only_reads(self):
        source = (SCRIPTS / 'prod_smoke.py').read_text(encoding='utf-8')
        tree = ast.parse(source)
        methods = {kw.value.value for node in ast.walk(tree) if isinstance(node, ast.Call)
                   for kw in node.keywords if kw.arg == 'method' and isinstance(kw.value, ast.Constant)}
        self.assertEqual(methods, {'GET'})
        for word in ('login_password', '/auth/login', 'data=', 'POST', 'PUT', 'DELETE'):
            self.assertNotIn(word, source)

    def test_writing_smoke_refuses_a_production_host(self):
        smoke = (SCRIPTS / 'smoke.py').read_text(encoding='utf-8')
        self.assertIn("(ROOT/'.local/production').exists()", smoke)
        self.assertNotIn('local development database', smoke)


if __name__ == '__main__':
    unittest.main()
