"""Check competitor review query results without warehouse or model calls."""
import ast
import json
from pathlib import Path
import unittest
from unittest.mock import Mock

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOKS = ['competitor-review-analysis.ipynb', 'competitor-review-analysis_en.ipynb']
COLUMNS = ['DATE', 'BRAND', 'SUBBRAND', 'REVIEW']


def read_reviews(name, rows, risk=False):
    notebook = json.loads((ROOT / name).read_text())
    marker = 'RISK DETECTION FOR COMPETITOR REVIEWS' if risk else 'LOAD COMPETITOR REVIEW DATA'
    source = next(''.join(cell['source']) for cell in notebook['cells']
                  if cell['cell_type'] == 'code' and marker in ''.join(cell['source']))
    if risk:
        # Execute the real query/table construction, excluding translation and uploads.
        nodes = [node for node in ast.parse(source).body
                 if isinstance(node, ast.Assign) and any(
                     isinstance(target, ast.Name) and target.id == 'risk_review'
                     or isinstance(target, ast.Attribute) and target.attr == 'columns'
                     and isinstance(target.value, ast.Name) and target.value.id == 'risk_review'
                     for target in node.targets)]
        code = compile(ast.Module(body=nodes, type_ignores=[]), name, 'exec')
    else:
        code = compile(source, name, 'exec')
    cursor = Mock()
    cursor.execute.return_value = iter(rows)
    namespace = {'pd': pd, 'cur': cursor, 'start_date': '2026-01-01', 'end_date': '2026-01-02'}
    exec(code, namespace)
    cursor.execute.assert_called_once()
    return namespace['risk_review' if risk else 'review']


class CompetitorInputTests(unittest.TestCase):
    def test_empty_query_retains_the_review_schema(self):
        for name in NOTEBOOKS:
            for risk in (False, True):
                with self.subTest(notebook=name, risk=risk):
                    reviews = read_reviews(name, [], risk)
                    self.assertTrue(reviews.empty)
                    self.assertEqual(list(reviews.columns), COLUMNS)
                    self.assertEqual(reviews.sort_values('DATE')['DATE'].unique().tolist(), [])

    def test_nonempty_query_preserves_rows_and_column_order(self):
        rows = [('2026-01-01', 'DemoA', 'LineA', 'Fictional review A'),
                ('2026-01-02', 'DemoB', 'LineB', 'Fictional review B')]
        expected = pd.DataFrame(rows, columns=COLUMNS)
        for name in NOTEBOOKS:
            for risk in (False, True):
                with self.subTest(notebook=name, risk=risk):
                    pd.testing.assert_frame_equal(read_reviews(name, rows, risk), expected)


if __name__ == '__main__':
    unittest.main()
