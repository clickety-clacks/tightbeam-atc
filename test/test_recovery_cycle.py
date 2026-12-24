"""Recovery cycles reread only missing, changed or invalidated scopes."""
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from atc_service import LiveService
from atc_upstream import Read
from test_service import PublishedReads, work

READY = {'version': '0.1.11', 'build': 1, 'sha': 'test'}
CLOSED = 40  # More than one interval's 32-scope history budget.


class RecoveryCycleTest(unittest.TestCase):
    def setUp(self):
        clock = patch('atc_service.now_ms', return_value=1000000)
        clock.start()
        self.addCleanup(clock.stop)
        self.gateway = PublishedReads()
        self.gateway.rows['work-items', None].append(dict(work(), id='other', title='Other'))
        for i in range(CLOSED):
            self.close(f'closed-{i}', 'other')

    def close(self, aid, wid):
        self.gateway.rows['assignments', None].append(dict(
            id=aid, holderKey='agent s_author', workItemId=wid, state='closed',
            effectKind='code', openedAt=2, closedAt=20))
        self.gateway.rows['attests', aid] = [dict(
            id='progress-' + aid, assignmentId=aid, kind='progress', ts=3,
            bySession='agent s_author', commitRefs=[])]

    def step(self, service):
        service.reads.pump()
        kind, value = service.events.get(timeout=5)
        self.assertEqual('read', kind)
        service._read_done(value)

    def drain(self, service):
        deadline = time.monotonic() + 10
        while service.reads.pending or service.reads.active:
            self.step(service)
            self.assertLess(time.monotonic(), deadline)

    def start(self):
        # Like LiveService.start(): the bootstrap is scheduled before the
        # feed is ready, and readiness resumes that cycle.
        service = LiveService(self.gateway)
        self.addCleanup(service.stop)
        service.rebuild()
        service._handle('ready', READY)
        return service

    def closed_history_reads(self):
        return sorted(call[2] for call in self.gateway.calls
                      if call[:2] == ('read', 'attests') and str(call[2]).startswith('closed-'))

    def test_reconnect_after_compaction_keeps_confirmed_closed_history(self):
        service = self.start()
        self.drain(service)
        service._publish()
        self.assertIsNotNone(service.last_complete)
        self.assertTrue(service.model.closed_sources_released)
        self.assertNotIn(('attests', 'closed-0'), service.model.inventories)
        service._handle('lost', 'test outage')
        # A contributor created during the outage is a genuinely missing scope.
        self.close('closed-new', 'other')
        self.gateway.calls.clear()
        service._handle('ready', READY)
        self.drain(service)
        service._publish()
        self.assertIn(('read', 'assignments', None), self.gateway.calls)
        self.assertEqual(['closed-new'], self.closed_history_reads())
        freshness = service.snapshot()['freshness']
        self.assertEqual('live', freshness['state'])
        self.assertEqual(1000000, freshness['lastCompleteAt'])
        # Restored facts still carry the outage until their next complete read.
        self.assertIsNone(freshness['reconciliation']['mode'])

    def test_interval_after_compaction_keeps_the_history_budget(self):
        service = self.start()
        self.drain(service)
        service._publish()
        self.gateway.calls.clear()
        service.rebuild(recovery=False)
        self.drain(service)
        service._publish()
        self.assertIn(('read', 'assignments', None), self.gateway.calls)
        self.assertEqual(service.scope_budget, len(self.closed_history_reads()))

    def test_reconnect_during_open_recovery_keeps_confirmed_history(self):
        service = self.start()
        # One item's complete assignment source keeps failing, which holds the
        # recovery cycle open after every history scope is confirmed.
        membership = self.gateway.assignment_membership
        def failing(wid, include_rows=False):
            if wid == 'work':
                return Read([], False, 10, 'published-membership', 'fixture-unavailable')
            return membership(wid, include_rows=include_rows)
        self.gateway.assignment_membership = failing
        while not (service.model.inventory('work-items').complete
                   and service.model.inventory('assignments').complete):
            self.step(service)
        self.assertTrue(service._request_item_assignments('work', changed=True))
        self.drain(service)
        self.assertIsNotNone(service.cycle)
        self.assertEqual('recovery', service.cycle['mode'])
        closed = [scope for scope in service._history_scopes()
                  if str(scope[1]).startswith('closed-')]
        self.assertEqual(CLOSED, len(closed))
        self.assertEqual(0, service.backstop.group(service.model, closed)['unconfirmedScopes'])
        # Another item's complete source replaces and releases its closed
        # contributors while the cycle is still open.
        self.assertTrue(service._request_item_assignments('other', changed=True))
        self.drain(service)
        self.assertIsNotNone(service.cycle)
        self.assertTrue(service.model.closed_sources_released)
        service._handle('lost', 'test outage')
        self.gateway.calls.clear()
        service._handle('ready', READY)
        self.drain(service)
        self.assertIn(('read', 'assignments', None), self.gateway.calls)
        self.assertEqual([], self.closed_history_reads())
        self.assertFalse({scope for scope in service.cycle['pending']
                          if str(scope[1]).startswith('closed-')})


    def test_reconnect_during_open_interval_keeps_confirmed_history(self):
        service = self.start()
        self.drain(service)
        service._publish()
        self.assertIsNotNone(service.last_complete)
        # The next interval opens with only its base scopes seen; a feed loss
        # turns that open cycle into a resumed recovery.
        service.rebuild(recovery=False)
        self.assertEqual('interval', service.cycle['mode'])
        service._handle('lost', 'test outage')
        self.assertEqual('recovery', service.cycle['mode'])
        self.gateway.calls.clear()
        service._handle('ready', READY)
        self.drain(service)
        service._publish()
        self.assertIn(('read', 'assignments', None), self.gateway.calls)
        self.assertEqual([], self.closed_history_reads())
        self.assertFalse([call for call in self.gateway.calls
                          if call[:2] in {('read', 'turns'), ('read', 'wakes'), ('read', 'messages')}])
        self.assertIsNone(service.cycle)
        self.assertEqual('live', service.snapshot()['freshness']['state'])

    def test_failed_detail_read_during_recovery_is_reconfirmed_before_settle(self):
        service = self.start()
        while not all(service.model.inventory(resource).complete for resource in (
                'work-items', 'sessions', 'assignments', 'decision-requests')):
            self.step(service)
        self.assertIsNotNone(service.cycle)
        # A notice names a decision request whose detail read then fails.
        # The failure marks the whole decision-request collection stale.
        service.change({'resource': 'decision requests', 'op': 'upsert',
                        'class': 'decision_request.ruled',
                        'refs': {'decisionRequestId': 'unavailable'}})
        self.drain(service)
        service._publish()
        self.assertIn(('detail', 'decision-requests', None, 'unavailable'), self.gateway.calls)
        self.assertEqual(2, self.gateway.calls.count(('read', 'decision-requests', None)))
        inventory = service.model.inventory('decision-requests')
        self.assertTrue(inventory.complete)
        self.assertFalse(inventory.stale)
        self.assertIsNone(service.cycle)
        freshness = service.snapshot()['freshness']
        self.assertEqual('live', freshness['state'])
        self.assertEqual(1000000, freshness['lastCompleteAt'])

if __name__ == '__main__':
    unittest.main()
