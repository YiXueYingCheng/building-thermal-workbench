"""Keep the public HTTP error-code table in sync without starting a workbench."""
import ast
import re
import unittest
from pathlib import Path


APP = Path(__file__).resolve().parent


def server_codes(source):
    codes = set()

    def collect(value, forwarding=None):
        if isinstance(value, ast.Constant) and isinstance(value.value, str):
            codes.add(value.value)
        elif ast.unparse(value) != forwarding:
            raise AssertionError(f"Unrecognised error-code producer at server.py:{value.lineno}: "
                                 f"{ast.unparse(value)}. Check its source before adding it to the guide.")

    def visit(node, function=None):
        if isinstance(node, ast.FunctionDef):
            function = node.name
        if isinstance(node, ast.Call) and ast.unparse(node.func) == 'self.error':
            code = node.args[2] if len(node.args) >= 3 else next(k.value for k in node.keywords if k.arg == 'code')
            # A 503 forwards the worker startup receipt. Its literal codes are counted below.
            collect(code, forwarding="startup['error_code']")
        elif isinstance(node, ast.Call):
            for keyword in node.keywords:
                if keyword.arg == 'error_code':
                    # Panel notifications copy an existing response into the local activity log.
                    if function == 'send' and ast.unparse(node.func) == 'panel.notice':
                        continue
                    collect(keyword.value, forwarding='code' if function == 'error' else None)
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if isinstance(key, ast.Constant) and key.value == 'error_code':
                    collect(value, forwarding='code' if function == 'error' else None)
        for child in ast.iter_child_nodes(node):
            visit(child, function)

    visit(ast.parse(source))
    return codes


def guide_codes(guide):
    table = guide.split('| HTTP | error_code |', 1)[1].split('\n\n', 1)[0]
    codes = set()
    for row in table.splitlines()[2:]:
        cell = row.strip().strip('|').split('|', 2)[1].strip()
        match = re.fullmatch(r'`([a-z][a-z0-9_]*)`', cell)
        if not match:
            raise AssertionError(f'Expected a single error code in the guide column: {cell!r}')
        codes.add(match[1])
    return codes


class AgentErrorCodeGuideTests(unittest.TestCase):
    def test_panel_copy_does_not_hide_an_unknown_response_code(self):
        source = """def send(self, value):
            panel.notice(error_code=value.get('error_code'))
            return dict(error_code='public_error')
        """
        self.assertEqual(server_codes(source), {'public_error'})
        with self.assertRaisesRegex(AssertionError, 'Unrecognised error-code producer'):
            server_codes(source.replace("'public_error'", "value.get('other_code')"))

    def test_guide_lists_exactly_the_codes_produced_by_the_http_api(self):
        implemented = server_codes((APP / 'server.py').read_text(encoding='utf8'))
        documented = guide_codes((APP.parent / 'docs/AGENT_GUIDE.md').read_text(encoding='utf8'))
        self.assertTrue(implemented, 'No HTTP error codes found in the server.')
        self.assertEqual(implemented, documented,
                         f'Missing from guide: {sorted(implemented - documented)}; '
                         f'only in guide: {sorted(documented - implemented)}')
