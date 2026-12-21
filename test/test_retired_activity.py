"""Retired holders retain item facts without retaining session histories."""
import json
import shutil
import subprocess
import sys
import threading
import time
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'server'))
from atc_service import LiveService
from test_service import PublishedReads
from test_assignment_source_failure import publication
from atc_upstream import Read


class RetiredActivityTest(unittest.TestCase):
    def gateway(self, retired):
        gateway = PublishedReads()
        gateway.rows['work-items', None][0]['state'] = 'closed'
        gateway.rows['assignments', None][0].update(state='closed', openedAt=2, closedAt=20)
        gateway.rows['sessions', None][0]['state'] = 'retired' if retired else 'active'
        gateway.rows['turns', 'agent s_author'] = [dict(
            seq=1, sessionKey='agent s_author', assignmentId='assignment',
            createdAt=100, startedAt=101, endedAt=700000, prompt='discard me')]
        return gateway

    def drain(self, service):
        deadline = time.monotonic() + 5
        while service.reads.pending or service.reads.active:
            service.reads.pump()
            kind, value = service.events.get(timeout=max(.01, deadline-time.monotonic()))
            self.assertEqual('read', kind)
            service._read_done(value)
            self.assertLess(time.monotonic(), deadline)

    def load(self, gateway):
        service = LiveService(gateway)
        self.addCleanup(service.stop)
        service.connected = True
        service.rebuild()
        self.drain(service)
        service._publish()
        return service

    def test_warm_and_fresh_retain_item_maxima_without_session_history(self):
        with patch('atc_service.now_ms', return_value=1000000):
            gateway = self.gateway(False)
            warm = self.load(gateway)
            gateway.rows['sessions', None][0]['state'] = 'retired'
            warm.rebuild(recovery=True)
            self.drain(warm)
            warm._publish()
            cold_gateway = self.gateway(True)
            cold = self.load(cold_gateway)
            for service in (warm, cold):
                self.assertEqual([], service.snapshot()['agents'])
                item = service.snapshot()['items'][0]
                self.assertEqual(700000, item['latestActivityAt'])
                self.assertEqual(700000, item['finishedAt'])
                self.assertTrue(item['finishedAtApproximate'])
                self.assertEqual({'work': 700000}, service.model.retired_item_activity)
                self.assertEqual({'work': 700000}, service.model.discoverable_retired_item_activity)
                self.assertFalse(any(scope == 'agent s_author' for resource, scope in service.model.inventories))
                self.assertNotIn('agent s_author', service.model.inventory('sessions').rows)
            self.assertEqual(1, cold_gateway.calls.count(('read', 'turns', 'agent s_author')))
            cold_gateway.calls.clear()
            cold.rebuild(recovery=False)
            self.drain(cold)
            cold._publish()
            self.assertNotIn(('read', 'turns', 'agent s_author'), cold_gateway.calls)

    def test_recovery_retirement_preserves_turn_winner_before_publication_release(self):
        with patch('atc_service.now_ms', return_value=1000000):
            gateway = self.gateway(False)
            warm = self.load(gateway)
            session = 'agent s_author'
            source = list(warm.model.session_activity_evidence[session]['source'])
            self.assertEqual(700000, warm.model.session_activity[session])
            items = deepcopy(warm.snapshot()['items'])
            gateway.rows['sessions', None][0]['state'] = 'retired'
            for _ in range(2):
                warm.rebuild(recovery=True)
                self.drain(warm)
                # The aggregate must survive the recovery commit itself, not
                # only a subsequent publication's inventory-release pass.
                self.assertEqual(700000, warm.model.session_activity[session])
                self.assertEqual(source, warm.model.session_activity_evidence[session]['source'])
                facts = warm.model.session_activity_facts(
                    session, warm.model.inventory('sessions').evidence())
                self.assertFalse(facts['complete'])
                self.assertEqual('unconfirmed', facts['freshness'])
                self.assertEqual(1000000, facts['unconfirmedSince'])
                warm._publish()
                self.assertEqual([], warm.snapshot()['agents'])
                self.assertEqual(items, warm.snapshot()['items'])
                self.assertNotIn(('turns', session), warm.model.inventories)
            # A genuinely returning current source reconfirms the same winner.
            gateway.rows['sessions', None][0]['state'] = 'active'
            warm.rebuild(recovery=True)
            self.drain(warm)
            warm._publish()
            self.assertEqual(700000, warm.model.session_activity[session])
            self.assertNotIn('_retainedAt', warm.model.session_activity_evidence[session])
            self.assertTrue(warm.snapshot()['agents'])

    @unittest.skipUnless(shutil.which('node'), 'Node.js is required for viewer tests')
    def test_unassigned_retired_jobref_only_activity_changes_display_not_finished_window(self):
        now = 40 * 86400000
        day = 86400000
        with patch('atc_service.now_ms', return_value=now):
            gateway = PublishedReads()
            template = gateway.rows['work-items', None][0]
            gateway.rows['work-items', None] = [
                dict(template, id='orphan', title='Orphan', state='open',
                     createdAt=now - 20 * day, rowVersion=now - 20 * day),
                dict(template, id='finished', title='Finished', state='closed',
                     createdAt=now - 2 * day, rowVersion=now - 2 * day),
            ]
            gateway.rows['assignments', None] = []
            gateway.rows['sessions', None] = [dict(sessionKey='agent s_helper', state='active')]
            gateway.rows['turns', 'agent s_helper'] = [
                dict(seq=1, sessionKey='agent s_helper', jobRef='orphan', endedAt=now - 3600000),
                dict(seq=2, sessionKey='agent s_helper', jobRef='finished', endedAt=now - 3600000),
            ]

            warm = self.load(gateway)
            before = {item['id']: item for item in warm.snapshot()['items']}
            self.assertEqual(now - 3600000, before['finished']['finishedAt'])
            gateway.rows['sessions', None][0]['state'] = 'retired'
            warm.rebuild(recovery=True)
            self.drain(warm)
            warm._publish()

            cold_gateway = deepcopy(gateway)
            cold = self.load(cold_gateway)
            warm_items = {item['id']: item for item in warm.snapshot()['items']}
            cold_items = {item['id']: item for item in cold.snapshot()['items']}

            self.assertEqual(now - 3600000, warm_items['orphan']['latestActivityAt'])
            self.assertEqual(now - 20 * day, cold_items['orphan']['latestActivityAt'])
            self.assertEqual([], warm_items['orphan']['holders'])
            self.assertEqual([], cold_items['orphan']['holders'])
            self.assertFalse(warm_items['orphan']['started'])
            self.assertFalse(cold_items['orphan']['started'])
            self.assertEqual(now - 3600000, warm_items['finished']['latestActivityAt'])
            self.assertEqual(now - 2 * day, cold_items['finished']['latestActivityAt'])
            self.assertEqual(now - 2 * day, warm_items['finished']['finishedAt'])
            self.assertEqual(now - 2 * day, cold_items['finished']['finishedAt'])
            self.assertTrue(warm_items['finished']['finishedAtApproximate'])
            self.assertTrue(cold_items['finished']['finishedAtApproximate'])
            self.assertEqual({}, warm.model.discoverable_retired_item_activity)
            self.assertEqual({}, cold.model.discoverable_retired_item_activity)

            script = """
                import {itemInWindow, orphanRadius} from './web/work-item-window.mjs';
                import {classifyWorkItemPlacement} from './web/work-item-tiers.mjs';
                const warm=JSON.parse(process.argv[1]);
                const fresh=JSON.parse(process.argv[2]);
                const now=Number(process.argv[3]);
                const visible=items=>items.filter(item=>itemInWindow(item,1,now));
                const search=items=>visible(items).filter(item=>item.title==='Finished');
                const warmVisible=visible(warm), freshVisible=visible(fresh);
                const warmOrphan=warm.find(item=>item.id==='orphan');
                const freshOrphan=fresh.find(item=>item.id==='orphan');
                console.log(JSON.stringify({
                  warmIds:warmVisible.map(item=>item.id), freshIds:freshVisible.map(item=>item.id),
                  warmCount:warmVisible.length, freshCount:freshVisible.length,
                  warmSearch:search(warm).map(item=>item.id), freshSearch:search(fresh).map(item=>item.id),
                  warmTier:classifyWorkItemPlacement(warmOrphan,{}).tier,
                  freshTier:classifyWorkItemPlacement(freshOrphan,{}).tier,
                  warmRadius:orphanRadius(warmOrphan,20,80,now),
                  freshRadius:orphanRadius(freshOrphan,20,80,now)
                }));
            """
            result = subprocess.run([
                shutil.which('node'), '--input-type=module', '-e', script,
                json.dumps(list(warm_items.values())), json.dumps(list(cold_items.values())), str(now),
            ], cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True, check=True)
            viewer = json.loads(result.stdout)
            self.assertEqual(['orphan'], viewer['warmIds'])
            self.assertEqual(viewer['warmIds'], viewer['freshIds'])
            self.assertEqual(viewer['warmCount'], viewer['freshCount'])
            self.assertEqual([], viewer['warmSearch'])
            self.assertEqual(viewer['warmSearch'], viewer['freshSearch'])
            self.assertEqual('perimeter', viewer['warmTier'])
            self.assertEqual(viewer['warmTier'], viewer['freshTier'])
            self.assertLess(viewer['warmRadius'], viewer['freshRadius'])

    def test_unlinked_retired_session_is_not_read_and_exact_finish_wins(self):
        with patch('atc_service.now_ms', return_value=1000000):
            gateway = self.gateway(True)
            gateway.rows['sessions', None].append(dict(sessionKey='agent s_unlinked', state='retired'))
            gateway.rows['finish-time', 'work'] = [dict(id='work', state='closed', finishedAt=800000)]
            service = self.load(gateway)
            item = service.snapshot()['items'][0]
            self.assertEqual(700000, item['latestActivityAt'])
            self.assertEqual(800000, item['finishedAt'])
            self.assertFalse(item['finishedAtApproximate'])
            self.assertNotIn(('read', 'turns', 'agent s_unlinked'), gateway.calls)

    @unittest.skipUnless(shutil.which('node'), 'Node.js is required for viewer tests')
    def test_published_item_outside_browser_window_keeps_retired_activity(self):
        now = 40 * 86400000
        with patch('atc_service.now_ms', return_value=now):
            gateway = self.gateway(False)
            warm = self.load(gateway)
            gateway.rows['sessions', None][0]['state'] = 'retired'
            warm.rebuild(recovery=True)
            self.drain(warm)
            warm._publish()
            cold = self.load(self.gateway(True))
            self.assertEqual(warm.snapshot()['items'], cold.snapshot()['items'])
            item = cold.snapshot()['items'][0]
            self.assertEqual(700000, item['latestActivityAt'])
            self.assertEqual(700000, item['finishedAt'])
            root = Path(__file__).resolve().parents[1]
            result = subprocess.run([shutil.which('node'), '--input-type=module', '-e',
                "import {itemInWindow} from './web/work-item-window.mjs';"
                "const item=JSON.parse(process.argv[1]);"
                "console.log(JSON.stringify([1,30].map(days=>itemInWindow(item,days,Number(process.argv[2])))));",
                json.dumps(item), str(now)], cwd=root, capture_output=True, text=True, check=True)
            self.assertEqual([False, False], json.loads(result.stdout))
            self.assertEqual([], cold.snapshot()['agents'])
            self.assertNotIn(('turns', 'agent s_author'), cold.model.inventories)

    def test_recovery_refreshes_retired_item_activity(self):
        with patch('atc_service.now_ms', return_value=1000000):
            gateway = self.gateway(True)
            service = self.load(gateway)
            gateway.rows['turns', 'agent s_author'][0]['endedAt'] = 900000
            service.rebuild(recovery=True)
            self.drain(service)
            service._publish()
            self.assertEqual(900000, service.snapshot()['items'][0]['latestActivityAt'])
            self.assertEqual(900000, service.snapshot()['items'][0]['finishedAt'])

    def test_partial_retired_history_retries_without_claiming_complete(self):
        with patch('atc_service.now_ms', return_value=1000000):
            gateway = self.gateway(True)
            gateway.partial.add(('turns', 'agent s_author'))
            service = self.load(gateway)
            self.assertIsNotNone(service.cycle)
            self.assertIn(('retired-turns', None, None), service.read_retries)
            self.assertEqual(700000, service.snapshot()['items'][0]['latestActivityAt'])
            gateway.partial.clear()
            gateway.rows['turns', 'agent s_author'][0]['endedAt'] = 800000
            service.read_retries['retired-turns', None, None] = (0, 0)
            service._retry_incomplete_reads()
            self.drain(service)
            service._publish()
            self.assertIsNone(service.cycle)
            self.assertEqual(800000, service.snapshot()['items'][0]['latestActivityAt'])
            self.assertNotIn(('turns', 'agent s_author'), service.model.inventories)

    def test_retired_turn_notice_folds_and_session_reappearance_rereads(self):
        with patch('atc_service.now_ms', return_value=1000000):
            gateway = self.gateway(True)
            service = self.load(gateway)
            gateway.calls.clear()
            for resource in ('messages', 'wakes'):
                self.assertFalse(service.change(dict(resource=resource,
                    refs={'sessionKey': 'agent s_author'}, payload={})))
            self.assertEqual([], gateway.calls)
            gateway.rows['turns', 'agent s_author'][0]['endedAt'] = 800000
            service.change(dict(resource='turns', refs={'sessionKey': 'agent s_author', 'turnSeq': 1},
                                payload={'sessionKey': 'agent s_author'}))
            self.drain(service)
            service._publish()
            self.assertEqual(800000, service.snapshot()['items'][0]['latestActivityAt'])
            self.assertNotIn(('turns', 'agent s_author'), service.model.inventories)
            gateway.rows['sessions', None][0]['state'] = 'active'
            gateway.rows['assignments', None][0]['state'] = 'open'
            gateway.calls.clear()
            service.rebuild(recovery=True)
            self.drain(service)
            service._publish()
            self.assertEqual(1, len(service.snapshot()['agents']))
            self.assertIn(('read', 'turns', 'agent s_author'), gateway.calls)
            fresh = self.load(gateway)
            self.assertEqual(fresh.snapshot()['items'], service.snapshot()['items'])
            self.assertEqual(fresh.snapshot()['agents'], service.snapshot()['agents'])

    def test_retired_turn_correlates_only_its_item_and_preserves_full_publication(self):
        for with_assignment in (False, True):
            with self.subTest(with_assignment=with_assignment), patch('atc_service.now_ms', return_value=1000000):
                gateway = self.gateway(True)
                other = dict(gateway.rows['work-items', None][0], id='unrelated')
                gateway.rows['work-items', None].append(other)
                gateway.rows['assignments', None].append(dict(
                    id='other-assignment', workItemId='unrelated', holderKey='other-retired',
                    state='closed', effectKind='code', closedAt=20))
                gateway.rows['sessions', None].append(dict(sessionKey='other-retired', state='retired'))
                gateway.rows['turns', 'other-retired'] = [dict(seq=2,
                    sessionKey='other-retired', assignmentId='other-assignment', endedAt=600000)]
                service = self.load(gateway)
                gateway.rows['turns', 'agent s_author'][0]['endedAt'] = 800000
                payload = {'sessionKey': 'agent s_author'}
                if with_assignment:
                    payload['assignmentId'] = 'assignment'
                gateway.calls.clear()
                with patch.object(service, 'rebuild', side_effect=AssertionError('unrelated recovery')):
                    service.change(dict(resource='turns',
                        refs={'sessionKey': 'agent s_author', 'turnSeq': 1}, payload=payload))
                    self.drain(service)
                    service._publish()
                self.assertEqual([('membership', 'work')],
                                 [c for c in gateway.calls if c[0] == 'membership'])
                self.assertNotIn(('read', 'turns', 'other-retired'), gateway.calls)
                self.assertNotIn(('read', 'assignments', None), gateway.calls)
                self.assertNotIn(('read', 'sessions', None), gateway.calls)
                fresh_gateway = self.gateway(True)
                fresh_gateway.rows = deepcopy(gateway.rows)
                fresh = self.load(fresh_gateway)
                self.assertEqual(publication(fresh.current), publication(service.current))
                self.assertNotIn(('turns', 'agent s_author'), service.model.inventories)

    def test_retired_turn_detail_failure_retries_without_global_recovery(self):
        with patch('atc_service.now_ms', return_value=1000000):
            gateway = self.gateway(True)
            service = self.load(gateway)
            before = publication(service.current)
            original = gateway.detail
            def failed(resource, key, scope=None):
                if resource == 'turns':
                    return Read([], False, 10, 'published-detail', 'TimeoutError')
                return original(resource, key, scope=scope)
            with patch.object(gateway, 'detail', side_effect=failed), patch.object(
                    service, 'rebuild', side_effect=AssertionError('unrelated recovery')):
                service.change(dict(resource='turns',
                    refs={'sessionKey': 'agent s_author', 'turnSeq': 1},
                    payload={'sessionKey': 'agent s_author'}))
                self.drain(service)
                service._publish()
            self.assertEqual(before['items'], publication(service.current)['items'])
            job = ('turns', 'agent s_author', 1)
            self.assertIn(job, service.read_retries)
            self.assertNotIn(('turns', 'agent s_author'), service.model.inventories)
            gateway.rows['turns', 'agent s_author'][0]['endedAt'] = 800000
            service.read_retries[job] = (0, 2)
            service._retry_incomplete_reads()
            self.drain(service)
            service._publish()
            self.assertNotIn(job, service.read_retries)
            self.assertEqual(800000, service.current['items'][0]['latestActivityAt'])
            fresh_gateway = self.gateway(True)
            fresh_gateway.rows = deepcopy(gateway.rows)
            fresh = self.load(fresh_gateway)
            self.assertEqual(publication(fresh.current), publication(service.current))

    def test_reconnect_catches_retired_activity_missed_during_outage(self):
        with patch('atc_service.now_ms', return_value=1000000):
            gateway = self.gateway(True)
            service = self.load(gateway)
            service._handle('lost', 'test outage')
            gateway.rows['turns', 'agent s_author'][0]['endedAt'] = 900000
            service._handle('ready', {'version': '0.1.11', 'build': 1, 'sha': 'test'})
            self.drain(service)
            service._publish()
            self.assertEqual(900000, service.snapshot()['items'][0]['latestActivityAt'])

    def test_compacted_reconnect_refreshes_membership_without_replaying_confirmed_history(self):
        with patch('atc_service.now_ms', return_value=1000000):
            gateway = self.gateway(False)
            service = self.load(gateway)
            self.assertTrue(service.model.closed_sources_released)
            message_scope = ('messages', 'agent s_author')
            self.assertTrue(service.model.inventory(*message_scope).complete)
            service._handle('lost', 'test outage')
            gateway.calls.clear()
            service._handle('ready', {'version': '0.1.11', 'build': 1, 'sha': 'test'})
            self.drain(service)
            service._publish()
            self.assertIn(('read', 'assignments', None), gateway.calls)
            self.assertNotIn(('read', *message_scope), gateway.calls)
            self.assertEqual('live', service.snapshot()['freshness']['state'])
            self.assertIsNotNone(service.snapshot()['freshness']['lastCompleteAt'])

    def test_recovery_does_not_duplicate_a_pending_session_collection(self):
        with patch('atc_service.now_ms', return_value=1000000):
            gateway = self.gateway(True)
            service = self.load(gateway)
            gateway.rows['sessions', None][0]['state'] = 'active'
            gateway.rows['assignments', None][0]['state'] = 'open'
            entered, release = threading.Event(), threading.Event()
            original = gateway.read
            def blocked(resource, scope=None):
                if resource == 'sessions':
                    entered.set()
                    if not release.wait(5):
                        raise TimeoutError('test did not release session collection')
                return original(resource, scope)
            gateway.read = blocked
            gateway.calls.clear()
            service.rebuild(recovery=True)
            try:
                service.reads.pump()
                self.assertTrue(entered.wait(2))
                while True:
                    kind, result = service.events.get(timeout=5)
                    service._handle(kind, result)
                    if kind == 'read' and result[0] == ('assignments', None, None):
                        break
                    service.reads.pump()
                self.assertNotIn(('sessions', None, 'agent s_author'), service.reads.pending)
            finally:
                release.set()
            self.drain(service)
            service._publish()
            self.assertNotIn(('detail', 'sessions', None, 'agent s_author'), gateway.calls)
            fresh = self.load(gateway)
            self.assertEqual(fresh.snapshot()['agents'], service.snapshot()['agents'])

    def test_retired_discovery_releases_each_page_before_the_next_session(self):
        import gc
        import queue
        import weakref
        from unittest.mock import Mock
        from atc_reads import ReadQueue
        from atc_upstream import Gateway

        class Row(dict):
            pass

        held, paths = [], []
        gateway = Gateway('http://example.invalid', Mock())
        def request(path):
            gc.collect()
            self.assertTrue(all(ref() is None for ref in held))
            paths.append(path)
            second = 'after=' in path
            session = 'first' if '/first/' in path else 'second'
            row = Row(seq=2 if second else 1, assignmentId=session,
                      endedAt=800000 if second else 700000, prompt='historical text')
            held.append(weakref.ref(row))
            return {'schemaVersion': 1, 'items': [row], 'page': {
                'hasMoreBefore': second, 'hasMoreAfter': not second,
                'newestCursor': 'next' if not second else 'end'}}
        gateway.request = request
        reads = ReadQueue(gateway, queue.Queue(), 1)
        self.addCleanup(reads.close)
        result = reads._read(('retired-turns', None, None),
                             ('marker', ('first', 'second'), {'first': 'work', 'second': 'work'}))
        self.assertTrue(result.complete, result.error)
        self.assertEqual(('marker', {'work': 800000}), result.folded)
        self.assertEqual([], result.rows)
        self.assertEqual(4, len(paths))
        self.assertTrue(all('/first/' in p for p in paths[:2]))
        self.assertTrue(all('/second/' in p for p in paths[2:]))
        gc.collect()
        self.assertTrue(all(ref() is None for ref in held))

    def test_new_session_reads_only_its_scopes_without_retired_rescan(self):
        from atc_payloads import PAYLOAD_POLICIES, SESSION_FIELDS
        with patch('atc_service.now_ms', return_value=1000000):
            gateway = self.gateway(True)
            service = self.load(gateway)
            service.policies = PAYLOAD_POLICIES
            marker = service.retired_activity_marker
            row = dict.fromkeys(SESSION_FIELDS) | dict(
                sessionKey='agent s_new', state='active', rowVersion=100,
                displayName='New', archetype='coder', capabilities={})
            gateway.rows['sessions', None].append(row)
            for resource in ('turns', 'wakes', 'messages'):
                gateway.rows[resource, 'agent s_new'] = []
            gateway.calls.clear()
            service.change(dict(resource='sessions', op='upsert',
                                **{'class': 'session.spawned'},
                                refs={'sessionKey': 'agent s_new'}, payload=row))
            self.drain(service)
            service._publish()
            self.assertEqual(marker, service.retired_activity_marker)
            self.assertIsNone(service.cycle)
            self.assertEqual({('read', resource, 'agent s_new')
                              for resource in ('turns', 'wakes', 'messages')},
                             set(gateway.calls))
            self.assertEqual(700000, service.snapshot()['items'][0]['latestActivityAt'])
            self.assertNotIn(('turns', 'agent s_author'), service.model.inventories)
