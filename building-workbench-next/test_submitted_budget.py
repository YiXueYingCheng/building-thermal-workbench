"""A known, submitted budget may move. An active preparation must still pass preflight."""
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import calculation_budget as budget


class SubmittedBudgetTests(unittest.TestCase):
    def setUp(self):
        self.root = Path('.').resolve()
        self.plan = {'id': 'review_'+'1'*32, 'cases':[{'step_minutes': 5}]}
        self.row = dict(id='batch_'+'b'*32,review=self.plan['id'],checksum='f'*64,plan=json.dumps(self.plan))

    def test_reopen_is_bound_to_exact_submission(self):
        row = self.row
        check = budget._bound_submission
        self.assertIs(check(self.root,[row],row['id'],self.plan,row['checksum']),row)
        for invalid in ([],[row,row],[dict(row,id='other')],[dict(row,checksum='changed')],
                        [dict(row,review='other')],[dict(row,plan=json.dumps(dict(self.plan,cases=[])))]):
            with self.assertRaises(ValueError):
                check(self.root,invalid,row['id'],self.plan,row['checksum'])

    def test_existing_check_cannot_change_submission_preflight(self):
        with patch.object(budget,'load_review',return_value=self.plan) as read, \
                patch.object(budget,'estimate',return_value=dict(id=self.plan['id'])) as estimate:
            args = (self.root,self.plan['id'],self.row['checksum'])
            result = budget.build(*args,submitted_batch=self.row['id'])
            read.assert_called_once_with(*args,historical=True)
            estimate.assert_called_once_with(self.root,self.plan,args[2],submitted_batch=self.row['id'])
            self.assertTrue(result['read_only'])
            self.assertEqual(result['submitted_batch'],self.row['id'])
            read.reset_mock()
            read.side_effect=ValueError('changed directory')
            with self.assertRaisesRegex(ValueError,'changed directory'):
                budget.build(*args)
            read.assert_called_once_with(*args)

    def test_wrong_review_id_is_never_used(self):
        with patch.object(budget, 'load_review',return_value=dict(self.plan,id='other')), \
                patch.object(budget,'estimate') as estimate:
            with self.assertRaises(ValueError):
                budget.build(self.root,self.plan['id'],self.row['checksum'],submitted_batch=self.row['id'])
            estimate.assert_not_called()
