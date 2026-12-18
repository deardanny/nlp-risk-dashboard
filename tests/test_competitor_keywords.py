"""Run competitor keyword loading and rating assembly with local SQL fixtures."""
import ast
import json
from pathlib import Path
import sqlite3
import unittest

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOKS = ['competitor-review-analysis.ipynb', 'competitor-review-analysis_en.ipynb']
LAYOUTS = [
    ['DATE', 'BRAND', 'KEYWORD', 'SENTIMENT', 'START_DT', 'END_DT'],
    ['ID', 'SENTIMENT', 'KEYWORD', 'BRAND', 'DATE', 'START_DT', 'END_DT'],
]


def run_ratings(name, rows, columns=LAYOUTS[0]):
    notebook = json.loads((ROOT / name).read_text())
    calls = []

    def summary(brand, pros, cons):
        calls.append(('summary', brand, pros, cons))
        return 'Fictional summary'

    def scores(brand, pros, cons):
        calls.append(('scores', brand, pros, cons))
        return '[8, 7, 6, 5, 4]'

    connection = sqlite3.connect(':memory:')
    try:
        connection.execute('CREATE TABLE COMPETITOR_KEYWORDS_TABLE (' +
                           ', '.join(column + ' TEXT' for column in columns) + ')')
        connection.executemany('INSERT INTO COMPETITOR_KEYWORDS_TABLE VALUES (' +
                               ', '.join('?' for _ in columns) + ')',
                               [[row.get(column, '') for column in columns] for row in rows])
        namespace = {'pd': pd, 'cur': connection.cursor(), 'start_date': '2026-01-01',
                     'end_date': '2026-01-02', 'COMPETITOR_BRANDS': ['DemoA', 'DemoB', 'Absent'],
                     'make_summary': summary, 'make_score': scores}
        for cell in notebook['cells']:
            source = ''.join(cell['source'])
            if cell['cell_type'] != 'code' or not any(marker in source for marker in
                    ['FROM COMPETITOR_KEYWORDS_TABLE', 'def make_score(']):
                continue
            # Keep the real SQL, dataframe transformations and rating loop.
            # Replace model functions and omit database upload/print statements.
            nodes = [node for node in ast.parse(source).body
                     if isinstance(node, (ast.Assign, ast.For))]
            exec(compile(ast.Module(body=nodes, type_ignores=[]), name, 'exec'), namespace)
        return namespace['df'], namespace['rating_output'], calls
    finally:
        connection.close()


class CompetitorKeywordTests(unittest.TestCase):
    def test_no_supported_keywords_produces_no_ratings_or_model_calls(self):
        cases = [[],
                 [{'DATE': '2025-12-31', 'BRAND': 'DemoA', 'KEYWORD': 'soft', 'SENTIMENT': 'satisfied'}],
                 [{'DATE': '2026-01-01', 'BRAND': 'DemoA', 'KEYWORD': 'unknown', 'SENTIMENT': 'unrecognized'}]]
        for name in NOTEBOOKS:
            for rows in cases:
                with self.subTest(notebook=name, rows=rows):
                    frame, output, calls = run_ratings(name, rows)
                    self.assertEqual(list(frame.columns), ['date', 'brand', 'keyword', 'sentiment'])
                    self.assertTrue(output.empty)
                    self.assertEqual(calls, [])
                    expected = ['START_DT', 'END_DT', 'BRAND', 'PROPERTY']
                    if name == 'competitor-review-analysis.ipynb':
                        expected.append('PROPERTY_EN')
                    self.assertEqual(list(output.columns), expected + ['RATING', 'SUMMARY'])

    def test_named_fields_preserve_keywords_despite_table_column_order(self):
        rows = [
            {'DATE': '2026-01-01', 'BRAND': 'DemoA', 'KEYWORD': 'soft', 'SENTIMENT': 'satisfied'},
            {'DATE': '2026-01-02', 'BRAND': 'DemoA', 'KEYWORD': 'stiff', 'SENTIMENT': 'unsatisfied'},
            {'DATE': '2026-01-02', 'BRAND': 'DemoB', 'KEYWORD': 'light', 'SENTIMENT': 'satisfied'},
            {'DATE': '2026-01-03', 'BRAND': 'DemoA', 'KEYWORD': 'outside', 'SENTIMENT': 'satisfied'},
        ]
        for name in NOTEBOOKS:
            for columns in LAYOUTS:
                with self.subTest(notebook=name, columns=columns):
                    frame, output, calls = run_ratings(name, rows, columns)
                    self.assertEqual(frame['keyword'].tolist(), ['soft', 'stiff', 'light'])
                    self.assertEqual(calls, [
                        ('summary', 'DemoA', ['soft'], ['stiff']),
                        ('scores', 'DemoA', ['soft'], ['stiff']),
                        ('summary', 'DemoB', ['light'], []),
                        ('scores', 'DemoB', ['light'], []),
                    ])
                    self.assertEqual(output['BRAND'].tolist(), ['DemoA'] * 5 + ['DemoB'] * 5)
                    self.assertEqual(output['RATING'].tolist(), [8, 7, 6, 5, 4] * 2)
                    self.assertTrue(output['SUMMARY'].eq('Fictional summary').all())


if __name__ == '__main__':
    unittest.main()
