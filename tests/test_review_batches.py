"""Exercise the review batch cells with synthetic rows, without API/warehouse calls."""
import ast
from contextlib import closing, redirect_stdout
import io
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
NOTEBOOKS = ['internal-review-analysis.ipynb', 'internal-review-analysis_en.ipynb.ipynb']


def read_reviews(name, rows, *, risk):
    notebook = json.loads((ROOT / name).read_text())
    marker = 'RISK KEYWORD DETECTION' if risk else 'LOAD REVIEW DATA'
    source = next(''.join(cell['source']) for cell in notebook['cells']
                  if cell['cell_type'] == 'code' and marker in ''.join(cell['source']))
    # Stop before keyword detection, translation and uploads.
    loader = source.partition('def detect_risk(')[0]
    with closing(sqlite3.connect(':memory:')) as db:
        db.execute('CREATE TABLE REVIEW_TABLE (DATE TEXT, BRAND TEXT, SUBBRAND TEXT, REVIEW TEXT, PROPERTY TEXT)')
        db.executemany('INSERT INTO REVIEW_TABLE VALUES (?, ?, ?, ?, ?)', rows)
        namespace = {'pd': pd, 'cur': db.cursor(), 'start': '20260101', 'end': '20260102'}
        exec(compile(loader, name, 'exec'), namespace)
        return namespace['risk_review' if risk else 'review']


def run_batch(name, reviews):
    notebook = json.loads((ROOT / name).read_text())
    source = next(''.join(cell['source']) for cell in notebook['cells']
                  if cell['cell_type'] == 'code' and 'col_sub, col_word, col_sentiment, col_date = ' in ''.join(cell['source']))
    calls, errors = [], []

    def extract_keywords(batch, brand):
        calls.append((brand, batch.tolist()))
        return "{'satisfied': ['soft'], 'unsatisfied': ['stiff']}"

    namespace = {'pd': pd, 'ast': ast, 'review': reviews,
                 'TARGET_SUBBRANDS': ['DemoA', 'DemoB', 'Absent'],
                 'start': '2026-01-01', 'end': '2026-01-02',
                 'extract_keywords': extract_keywords,
                 'time': SimpleNamespace(sleep=lambda seconds: errors.append(seconds))}
    with redirect_stdout(io.StringIO()):
        exec(compile(source, name, 'exec'), namespace)
    return calls, errors, namespace['output']


def run_ratings(name, keywords):
    notebook = json.loads((ROOT / name).read_text())
    summary = Mock(return_value='Fictional summary')
    score = Mock(return_value='[8, 7, 6, 5, 4]')
    with closing(sqlite3.connect(':memory:')) as db, redirect_stdout(io.StringIO()):
        keywords.to_sql('KEYWORDS_TABLE', db, index=False)
        namespace = {'pd': pd, 'cur': db.cursor(), 'start': '2026-01-01', 'end': '2026-01-02',
                     'TARGET_SUBBRANDS': ['DemoA', 'DemoB', 'Absent'],
                     'make_summary': summary, 'make_score': score}
        for cell in notebook['cells']:
            source = ''.join(cell['source'])
            if cell['cell_type'] != 'code' or not any(marker in source for marker in
                    ('FROM KEYWORDS_TABLE', 'def make_score(', 'rating_records = []')):
                continue
            # Run the query, property definitions and rating loop without live models or uploads.
            nodes = [node for node in ast.parse(source).body if isinstance(node, (ast.Assign, ast.For))]
            exec(compile(ast.Module(body=nodes, type_ignores=[]), name, 'exec'), namespace)
        return namespace['rating_output'], summary.call_args_list, score.call_args_list


class ReviewBatchTests(unittest.TestCase):
    def test_review_and_risk_queries_preserve_schema_and_date_filter(self):
        columns = ['DATE', 'BRAND', 'SUBBRAND', 'REVIEW']
        inside = ('20260101', 'Demo', 'DemoA', 'Fictional review', 'Softness')
        outside = ('20260103', 'Demo', 'DemoB', 'Later review', 'Fit')
        for name in NOTEBOOKS:
            for risk in (False, True):
                for records in ([], [inside]):
                    with self.subTest(notebook=name, risk=risk, matches=len(records)):
                        reviews = read_reviews(name, records + [outside], risk=risk)
                        expected = pd.DataFrame([row[:4] for row in records], columns=columns)
                        pd.testing.assert_frame_equal(reviews, expected)

    def test_ratings_use_the_keywords_written_by_the_batch(self):
        reviews = pd.DataFrame([['20260101', 'Demo', 'DemoA', 'Fictional review']],
                               columns=['DATE', 'BRAND', 'SUBBRAND', 'REVIEW'])
        for name in NOTEBOOKS:
            _, _, keywords = run_batch(name, reviews)
            reordered = keywords[keywords.columns[::-1]].assign(ID=[1, 2])
            for table in (keywords, reordered):
                with self.subTest(notebook=name, columns=list(table.columns)):
                    ratings, summaries, scores = run_ratings(name, table)
                    self.assertEqual(summaries, [call(['soft'], ['stiff'])])
                    self.assertEqual(scores, summaries)
                    self.assertEqual(ratings['SUBBRAND'].tolist(), ['DemoA'] * 5)
                    self.assertEqual(ratings['RATING'].tolist(), [8, 7, 6, 5, 4])

    def test_no_usable_keywords_means_no_ratings_or_model_calls(self):
        columns = ['DATE', 'START_DT', 'END_DT', 'SUBBRAND', 'KEYWORD', 'SENTIMENT']
        rows = [['2026-01-03', 'soft', 'satisfied'], ['2026-01-01', 'light', 'unknown'],
                ['2026-01-01', None, 'satisfied'], ['2026-01-01', '   ', 'unsatisfied']]
        for name in NOTEBOOKS:
            for records in ([], rows):
                with self.subTest(notebook=name, rows=len(records)):
                    table = pd.DataFrame([[date, '2026-01-01', '2026-01-02', 'DemoA', word, sentiment]
                                          for date, word, sentiment in records], columns=columns)
                    ratings, summaries, scores = run_ratings(name, table)
                    self.assertTrue(ratings.empty)
                    self.assertIn('SUMMARY', ratings)
                    self.assertEqual((summaries, scores), ([], []))

    def test_batches_use_the_loaded_review_column_and_keep_all_rows(self):
        reviews = pd.DataFrame({
            'DATE': ['20260101'] * 5 + ['20260102'],
            'BRAND': ['Demo'] * 6,
            'SUBBRAND': ['DemoA', 'DemoB', 'DemoA', 'DemoA', 'DemoA', 'DemoA'],
            'REVIEW': [f'Fictional review {i}' for i in range(6)],
        }, index=[2, 8, 15, 30, 41, 70])
        expected_calls = [
            ('DemoA', ['Fictional review 0', 'Fictional review 2', 'Fictional review 3']),
            ('DemoA', ['Fictional review 4']),
            ('DemoA', ['Fictional review 5']),
            ('DemoB', ['Fictional review 1']),
        ]
        for name in NOTEBOOKS:
            with self.subTest(notebook=name):
                calls, errors, output = run_batch(name, reviews)
                self.assertEqual(calls, expected_calls)
                self.assertEqual(errors, [])
                self.assertEqual(len(output), 8)
                self.assertEqual(output['SUBBRAND'].tolist(), ['DemoA'] * 6 + ['DemoB'] * 2)
                self.assertEqual(output['DATE'].tolist(), ['2026-01-01'] * 4 + ['2026-01-02'] * 2 + ['2026-01-01'] * 2)
                self.assertEqual(output['KEYWORD'].tolist(), ['soft', 'stiff'] * 4)

    def test_empty_review_table_makes_no_model_calls(self):
        reviews = pd.DataFrame(columns=['DATE', 'BRAND', 'SUBBRAND', 'REVIEW'])
        for name in NOTEBOOKS:
            with self.subTest(notebook=name):
                calls, errors, output = run_batch(name, reviews)
                self.assertEqual(calls, [])
                self.assertEqual(errors, [])
                self.assertTrue(output.empty)
                self.assertEqual(list(output.columns), ['DATE', 'START_DT', 'END_DT', 'SUBBRAND', 'KEYWORD', 'SENTIMENT'])


if __name__ == '__main__':
    unittest.main()
