"""Preview-managed real WBC recorder test. EGO off, isolated network, synthetic IMU.
Usage: python3 -I webui/dev/wbc_capture_check.py BUILD_DIR
GET / returns evidence; the parent remains alive until preview_stop.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parents[2]


def child(build, run):
    assert sorted(name for _, name in socket.if_nameindex()) == ['lo']
    assert os.environ['ROS_LOCALHOST_ONLY'] == '1'
    assert os.readlink('/proc/self/ns/net') != os.environ['HOST_NET']
    import rclpy
    from sensor_msgs.msg import Imu
    from capture_recorder.srv import StartRecording, StopRecording
    from rclpy.qos import qos_profile_sensor_data
    rclpy.init()
    node = rclpy.create_node('webui_offline_capture_probe')
    pub = node.create_publisher(Imu, '/imu', qos_profile_sensor_data)
    start = node.create_client(StartRecording, '/recording/start')
    stop = node.create_client(StopRecording, '/recording/stop')
    binary = build / 'install/capture_recorder/lib/capture_recorder/capture_node'
    with (run / 'recorder.log').open('w') as log:
        proc = subprocess.Popen([str(binary), '--ros-args', '-p', 'ego_enabled:=false',
            '-p', f'output_dir:={run / "recordings/raw"}', '-p', 'topics:=[/imu]'],
            stdout=log, stderr=subprocess.STDOUT)
        try:
            assert start.wait_for_service(timeout_sec=15), 'start service unavailable'
            assert stop.wait_for_service(timeout_sec=5)
            deadline = time.monotonic() + 10
            while pub.get_subscription_count() == 0 and time.monotonic() < deadline:
                rclpy.spin_once(node, timeout_sec=0.05)
            assert pub.get_subscription_count() == 1
            def call(client, req):
                future = client.call_async(req)
                rclpy.spin_until_future_complete(node, future, timeout_sec=15)
                assert future.done(), 'service timed out'
                return future.result()
            request = StartRecording.Request(request_id='offline-001', task='无设备录制验证')
            first = call(start, request)
            assert first.success, first.error
            duplicate = call(start, request)
            assert duplicate.success and duplicate.session_id == first.session_id
            refused = call(stop, StopRecording.Request(session_id='wrong-id'))
            assert not refused.success
            for index in range(40):
                msg = Imu()
                msg.header.stamp = node.get_clock().now().to_msg()
                msg.orientation.w = 1.0
                msg.linear_acceleration.z = 9.81
                msg.angular_velocity.x = index / 100
                pub.publish(msg)
                rclpy.spin_once(node, timeout_sec=0.025)
            time.sleep(0.3)
            end = call(stop, StopRecording.Request(session_id=first.session_id, request_id=request.request_id))
            assert end.success, end.error
            again = call(stop, StopRecording.Request(session_id=first.session_id))
            assert again.success
            session = Path(first.path)
            assert session.is_relative_to(run)
            metadata = json.loads((session / 'session.json').read_text())
            assert metadata['schema_version'] == 6 and metadata['status'] == 'saved'
            assert metadata['ego_enabled'] is False and metadata['queue_dropped'] == 0
            assert metadata['message_counts']['/imu'] == 40, metadata
            evidence = {'status': 'recorded', 'session': str(session), 'messages': 40,
                        'duplicate_start': True, 'wrong_stop_rejected': True,
                        'duplicate_stop': True, 'ego_enabled': False,
                        'network_namespace': os.readlink('/proc/self/ns/net')}
        finally:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            node.destroy_node()
            rclpy.shutdown()
        assert proc.returncode == 0, proc.returncode
    evidence['recorder_exit_code'] = proc.returncode
    (run / 'capture-result.json').write_text(json.dumps(evidence, indent=2))


def parent(build):
    run = Path(tempfile.mkdtemp(prefix='wbc-roundtrip.', dir=ROOT / 'webui/runtime'))
    state = {'status': 'running', 'artifacts': str(run)}
    processes = set()
    process_lock = threading.Lock()
    stopping = threading.Event()

    def stop_group(proc):
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        # Also remove descendants even if the group leader exited first.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()

    def execute(command, *, env, log, timeout):
        with process_lock:
            if stopping.is_set():
                raise RuntimeError('test stopping')
            proc = subprocess.Popen(command, env=env, cwd=ROOT, stdout=log,
                                    stderr=subprocess.STDOUT, start_new_session=True)
            processes.add(proc)
        try:
            return proc.wait(timeout=timeout)
        finally:
            stop_group(proc)
            with process_lock:
                processes.discard(proc)

    def shutdown(signum, frame):
        stopping.set()
        with process_lock:
            active = list(processes)
        for proc in active:
            stop_group(proc)
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, shutdown)
    signal.signal(signal.SIGINT, shutdown)

    def work():
        try:
            env = {'HOME': str(run), 'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8',
                   'HOST_NET': os.readlink('/proc/self/ns/net'), 'ROS_LOCALHOST_ONLY': '1',
                   'ROS_DOMAIN_ID': '167', 'RMW_IMPLEMENTATION': 'rmw_fastrtps_cpp',
                   'ROS_LOG_DIR': str(run / 'ros-log')}
            command = ['unshare', '--user', '--map-root-user', '--net', 'bash', '--noprofile', '--norc', '-c',
                'set -e; ip link set lo up; source /opt/ros/jazzy/setup.bash; source "$1/install/setup.bash"; exec /usr/bin/python3 "$2" "$1" --child "$3"',
                '_', str(build), str(Path(__file__).resolve()), str(run)]
            with (run / 'check.log').open('w') as log:
                code = execute(command, env=env, log=log, timeout=90)
            assert code == 0, f'capture exit {code}; see check.log'
            evidence = json.loads((run / 'capture-result.json').read_text())
            session = Path(evidence['session'])
            def hashes():
                return {str(p.relative_to(session)): hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in session.rglob('*') if p.is_file()}
            before = hashes()
            env = os.environ.copy()
            env.pop('PYTHONPATH', None)
            env.update(UV_OFFLINE='1', RERUN_ANALYTICS_ENABLED='false')
            output = run / 'replay'
            with (run / 'replay.log').open('w') as log:
                code = execute([str(ROOT / 'rp_teleop/scripts/replay_recording.sh'),
                    str(session), '--output', str(output), '--save-only'],
                    env=env, log=log, timeout=90)
            assert code == 0, 'replay failed; see replay.log'
            report = json.loads((output / 'report.json').read_text())
            assert report['status'] == 'complete' and report['message_count'] == 40
            with (run / 'verify.log').open('w') as log:
                code = execute([str(ROOT / 'rp_teleop/.venv-replay/bin/rerun'),
                    'rrd', 'verify', str(output / 'replay.rrd')], env=env, log=log, timeout=30)
            assert code == 0
            assert hashes() == before, 'raw data changed during replay'
            state.update(evidence, status='passed', replay_messages=report['message_count'],
                         raw_unchanged=True, decoder_verified=True)
        except Exception as exc:
            state.update(status='failed', error=str(exc))
        (run / 'result.json').write_text(json.dumps(state, indent=2))
        print(json.dumps(state), flush=True)
    class Handler(BaseHTTPRequestHandler):
        def do_HEAD(self):
            self.send_response(200)
            self.end_headers()

        def do_GET(self):
            body = json.dumps(state, ensure_ascii=False, indent=2).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    threading.Thread(target=work, daemon=True).start()
    ThreadingHTTPServer(('127.0.0.1', 18094), Handler).serve_forever()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('build', type=Path)
    parser.add_argument('--child', type=Path)
    args = parser.parse_args()
    build = args.build.resolve(strict=True)
    assert build.is_relative_to(ROOT / 'webui/runtime')
    if args.child:
        child(build, args.child.resolve(strict=True))
    else:
        parent(build)
