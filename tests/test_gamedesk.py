import importlib.machinery
import json
from pathlib import Path
import subprocess
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

desk = importlib.machinery.SourceFileLoader('gamedesk', str(Path(__file__).parents[1] / 'gamedesk')).load_module()


class BrokerTests(unittest.TestCase):
    def test_offline_request_is_rejected_and_not_queued(self):
        broker = desk.Broker()
        with self.assertRaisesRegex(RuntimeError, 'offline'):
            broker.switch_mac(timeout=0.1)
        self.assertIsNone(broker.poll({}))

    def test_unclaimed_request_expires_and_never_replays(self):
        broker = desk.Broker()
        broker.poll({})
        with self.assertRaisesRegex(RuntimeError, 'kedaluwarsa'):
            broker.switch_mac(timeout=0.02)
        self.assertIsNone(broker.poll({}))
        self.assertIsNone(broker.poll({}))

    def test_claim_once_acknowledge_and_reject_concurrent_request(self):
        broker = desk.Broker()
        broker.poll({})
        results = []
        worker = threading.Thread(target=lambda: results.append(broker.switch_mac(timeout=2)))
        worker.start()
        job = None
        for _ in range(100):
            job = broker.poll({})
            if job:
                break
            time.sleep(0.005)
        self.assertIsNotNone(job)
        self.assertGreater(job['remaining_ms'], 0)
        self.assertIsNone(broker.poll({}))
        self.assertFalse(broker.acknowledge('wrong-job', True, 'wrong'))
        with self.assertRaisesRegex(RuntimeError, 'masih berjalan'):
            broker.switch_mac(timeout=0.1)
        self.assertTrue(broker.acknowledge(job['id'], True, 'dispatched'))
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results, ['dispatched'])
        self.assertFalse(broker.acknowledge(job['id'], True, 'duplicate'))

    def test_claimed_request_timeout_does_not_claim_physical_success(self):
        broker = desk.Broker()
        broker.poll({})
        errors = []
        def switch():
            try:
                broker.switch_mac(timeout=0.1)
            except RuntimeError as error:
                errors.append(str(error))
        worker = threading.Thread(target=switch)
        worker.start()
        job = None
        for _ in range(20):
            job = broker.poll({})
            if job:
                break
            time.sleep(0.002)
        self.assertIsNotNone(job)
        worker.join(1)
        self.assertIn('hasil fisik belum diketahui', errors[0])
        self.assertFalse(broker.acknowledge(job['id'], True, 'late'))
        self.assertIsNone(broker.poll({}))


class AddressTests(unittest.TestCase):
    def test_tailscale_cgn_address_is_supported(self):
        self.assertEqual(desk.validate_address('100.97.34.128', 'tailscale'), '100.97.34.128')
        self.assertEqual(desk.agent_url({'network': 'tailscale', 'tailscale_ip': '100.97.34.128',
                                        'lan_ip': '192.168.1.8', 'port': 48732}),
                         'http://100.97.34.128:48732')

    def test_public_or_unspecified_addresses_are_rejected(self):
        for address in ('8.8.8.8', '0.0.0.0', '127.0.0.1'):
            for network in ('lan', 'tailscale'):
                with self.assertRaises(ValueError):
                    desk.validate_address(address, network)

    def test_existing_lan_configuration_keeps_its_endpoint(self):
        self.assertEqual(desk.agent_url({'lan_ip': '192.168.1.8', 'port': 48732}),
                         'http://192.168.1.8:48732')


class SignalSwitchTests(unittest.TestCase):
    def setUp(self):
        self.broker = desk.Broker()
        self.broker.poll({'signal_control': True, 'signal_state_feedback': True,
                          'ddc_monitor_present': False})
        self.config = {'signal_display_uuid': 'arzopa-uuid'}

    def test_offline_or_old_agent_cannot_disconnect_mac(self):
        self.broker.agent_info['signal_control'] = False
        with patch('display_signal.MacDisplaySignal') as display:
            with self.assertRaisesRegex(RuntimeError, 'belum online'):
                self.broker.switch_signal(self.config, 'lenovo')
            display.assert_not_called()

    def test_destination_is_prepared_before_releasing_mac_signal(self):
        order = []
        with patch('display_signal.MacDisplaySignal') as display, \
                patch.object(self.broker, 'switch_agent', side_effect=lambda action: order.append(action) or 'ready'), \
                patch.object(desk.subprocess, 'run') as run:
            display.return_value.set_enabled.side_effect = lambda enabled: order.append(enabled)
            self.broker.switch_signal(self.config, 'lenovo')
            self.assertEqual(order, ['lenovo', False])
            run.assert_not_called()  # No DDC write to an unplugged Xiaomi.

    def test_agent_failure_keeps_mac_video_available(self):
        with patch('display_signal.MacDisplaySignal') as display, \
                patch.object(self.broker, 'switch_agent', side_effect=RuntimeError('agent failed')):
            with self.assertRaisesRegex(RuntimeError, 'agent failed'):
                self.broker.switch_signal(self.config, 'lenovo')
            display.return_value.set_enabled.assert_called_once_with(True)
            self.assertEqual(self.broker.last_request['result'], 'failed')
            self.assertFalse(self.broker.switch_lock.locked())

    def test_mac_video_is_restored_before_requesting_windows_standby(self):
        order = []
        with patch('display_signal.MacDisplaySignal') as display, \
                patch.object(self.broker, 'switch_agent', side_effect=lambda action: order.append(action) or 'ready'):
            display.return_value.set_enabled.side_effect = lambda enabled: order.append(enabled)
            self.broker.switch_signal(self.config, 'mac')
            self.assertEqual(order, [True, 'mac'])

    def test_old_agent_without_power_feedback_cannot_release_mac(self):
        self.broker.agent_info['signal_state_feedback'] = False
        with patch('display_signal.MacDisplaySignal') as display:
            with self.assertRaisesRegex(RuntimeError, 'belum online'):
                self.broker.switch_signal(self.config, 'lenovo')
            display.assert_not_called()

    def test_mac_is_reconnected_when_disconnect_fails_after_windows_wakes(self):
        with patch('display_signal.MacDisplaySignal') as display, \
                patch.object(self.broker, 'switch_agent', return_value='ready'):
            display.return_value.set_enabled.side_effect = [RuntimeError('disconnect failed'), None]
            with self.assertRaisesRegex(RuntimeError, 'disconnect failed'):
                self.broker.switch_signal(self.config, 'lenovo')
            self.assertEqual([call.args[0] for call in display.return_value.set_enabled.call_args_list], [False, True])

    def test_concurrent_switch_is_rejected_before_hardware_changes(self):
        self.broker.switch_lock.acquire()
        with patch('display_signal.MacDisplaySignal') as display:
            with self.assertRaisesRegex(RuntimeError, 'masih berjalan'):
                self.broker.switch_signal(self.config, 'mac')
            display.assert_not_called()


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.config = {'port': 0, 'lan_ip': '192.168.1.8', 'cli_token': 'local-cli-secret',
                       'agent_token': 'limited-agent-secret', 'm1ddc': '/fake/m1ddc',
                       'display_uuid': 'xiaomi-uuid',
                       'windows': {'exe': r'C:\Tools\ControlMyMonitor.exe',
                                   'monitor': 'xiaomi-serial', 'mac_input': 16}}
        self.broker = desk.Broker()
        self.server = desk.ThreadingHTTPServer(('127.0.0.1', 0), desk.handler_class(self.config, self.broker))
        self.config['port'] = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(1)

    def request(self, path, token, payload=None):
        request = urllib.request.Request(f"http://127.0.0.1:{self.server.server_port}{path}",
                                         data=None if payload is None else json.dumps(payload).encode(),
                                         headers={'Authorization': 'Bearer ' + token,
                                                  'Content-Type': 'application/json'})
        try:
            with self.opener.open(request, timeout=3) as response:
                return response.status, json.load(response)
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_unauthorized_or_agent_cannot_switch_and_cli_cannot_poll(self):
        with patch.object(desk.subprocess, 'run') as run:
            for token in ('wrong', self.config['agent_token']):
                status, _ = self.request('/switch', token, {'target': 'lenovo'})
                self.assertEqual(status, 403)
            status, _ = self.request('/agent/poll', self.config['cli_token'], {})
            self.assertEqual(status, 403)
            run.assert_not_called()

    def test_read_request_does_not_switch_monitor(self):
        with patch.object(desk.subprocess, 'run') as run:
            status, _ = self.request('/switch', self.config['cli_token'])
            self.assertEqual(status, 403)
            run.assert_not_called()

    def test_mac_to_lenovo_targets_only_xiaomi_and_reports_dispatch(self):
        result = subprocess.CompletedProcess([], 0, '', '')
        with patch.object(desk.subprocess, 'run', return_value=result) as run:
            value = desk.api(self.config, '/switch', {'target': 'lenovo'})
            self.assertIn('18', value['message'])
            self.assertIn('belum diverifikasi', value['note'])
            self.assertEqual(run.call_args.args[0], ['/fake/m1ddc', 'display', 'xiaomi-uuid', 'set', 'input', '18'])

    def test_m1ddc_failure_is_not_reported_as_success(self):
        result = subprocess.CompletedProcess([], 1, '', 'display missing')
        with patch.object(desk.subprocess, 'run', return_value=result):
            with self.assertRaisesRegex(RuntimeError, 'display missing'):
                desk.api(self.config, '/switch', {'target': 'lenovo'})

    def test_swapped_cables_use_configured_lenovo_input(self):
        self.config['lenovo_input'] = 16
        with patch.object(desk.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, '', '')) as run:
            value = desk.api(self.config, '/switch', {'target':'lenovo'})
            self.assertIn('16', value['message'])
            self.assertEqual(run.call_args.args[0], ['/fake/m1ddc','display','xiaomi-uuid','set','input','16'])

    def test_invalid_configured_input_is_not_sent_to_monitor(self):
        self.config['lenovo_input'] = 0
        with patch.object(desk.subprocess, 'run') as run:
            status, _ = self.request('/switch', self.config['cli_token'], {'target':'lenovo'})
            self.assertEqual(status, 400)
            run.assert_not_called()

    def test_mac_request_reaches_windows_and_waits_for_completion(self):
        token = self.config['agent_token']
        self.request('/agent/poll', token, {'computer': 'Lenovo'})
        results = []
        worker = threading.Thread(target=lambda: results.append(desk.api(self.config, '/switch', {'target': 'mac'})))
        worker.start()
        job = None
        for _ in range(100):
            status, value = self.request('/agent/poll', token, {'computer': 'Lenovo'})
            job = value['job']
            if job:
                break
            time.sleep(0.005)
        self.assertIsNotNone(job)
        self.assertEqual(job['action'], 'mac')
        self.assertEqual(self.request('/agent/poll', token, {})[1]['job'], None)
        status, value = self.request('/agent/ack', token, {'id': job['id'], 'ok': True, 'detail': 'Windows command completed'})
        self.assertEqual(status, 200)
        worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(results[0]['message'], 'Windows command completed')

    def test_installer_has_only_limited_agent_token_and_windows_config(self):
        status, value = self.request('/agent.ps1', self.config['agent_token'])
        self.assertEqual(status, 200)
        self.assertNotIn(self.config['cli_token'], json.dumps(value))
        self.assertEqual(value['config']['monitor'], 'xiaomi-serial')
        self.assertIn('System.Diagnostics.Process', value['script'])


if __name__ == '__main__':
    unittest.main()
