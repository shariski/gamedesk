"""Unprivileged, bounded-output iPhone diagnostics and developer telemetry bridge."""
import argparse
import asyncio
import json
import os
import signal
import sys

from .ios_capture import connect, emit, game_info
from .phone_metrics import graphics_record, health_record, process_record


async def sensor_stream(lockdown, developer_mode):
    from pymobiledevice3.services.diagnostics import DiagnosticsService
    while True:
        try:
            async with DiagnosticsService(lockdown) as diagnostics:
                while True:
                    async with asyncio.timeout(8):
                        wifi = await diagnostics.get_wifi()
                        battery = await diagnostics.get_battery_info()
                    emit(health_record(wifi, battery, developer_mode))
                    await asyncio.sleep(5)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            emit({'kind': 'telemetry_status', 'component': 'health', 'status': 'unavailable',
                  'message': f'{type(error).__name__}: {str(error)[:300]}'})
            await asyncio.sleep(10)


async def command_stream(component, arguments, executable):
    while True:
        child = await asyncio.create_subprocess_exec(
            sys.executable, '-u', '-m', 'pymobiledevice3', *arguments,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        errors = []
        async def drain_errors():
            async for line in child.stderr:
                errors.append(line.decode(errors='replace').strip())
                del errors[:-8]
        reader = asyncio.create_task(drain_errors())
        first_graphics = True
        try:
            emit({'kind': 'telemetry_status', 'component': component, 'status': 'starting'})
            async for line in child.stdout:
                try:
                    raw = json.loads(line)
                except ValueError:
                    continue
                if component == 'graphics':
                    # The first GPU sample covers less than a second, as in Graphics.fps().
                    if first_graphics:
                        first_graphics = False
                        continue
                    record = graphics_record(raw)
                else:
                    record = process_record(raw, executable)
                if record:
                    emit(record)
            await child.wait()
            emit({'kind': 'telemetry_status', 'component': component, 'status': 'unavailable',
                  'message': '\n'.join(errors)[-900:] or f'Developer stream ended ({child.returncode}).'})
        finally:
            if child.returncode is None:
                child.terminate()
                try:
                    await asyncio.wait_for(child.wait(), 2)
                except TimeoutError:
                    child.kill()
                    await child.wait()
            reader.cancel()
            await asyncio.gather(reader, return_exceptions=True)
        await asyncio.sleep(15)


async def stream(args):
    from pymobiledevice3.services.mobile_image_mounter import MobileImageMounterService
    async with await connect(args.udid) as lockdown:
        game = await game_info(lockdown)
        developer_mode = None
        try:
            async with MobileImageMounterService(lockdown) as mounter:
                developer_mode = await mounter.query_developer_mode_status()
        except Exception:
            pass
        emit({'kind': 'ready', 'source': 'iPhone diagnostics and DVT telemetry',
              'developer_mode': developer_mode, 'process': game['process'],
              'fps_scope': 'Whole-display Core Animation; not game simulation FPS or input latency',
              'gpu_scope': 'Whole-device GPU; not exclusively the game'})
        tasks = [asyncio.create_task(sensor_stream(lockdown, developer_mode))]
        if developer_mode:
            tasks.append(asyncio.create_task(command_stream('graphics',
                ['developer', 'dvt', 'graphics', '--udid', lockdown.udid], game['process'])))
            keys = ['pid', 'name', 'cpuUsage', 'memResidentSize', 'physFootprint']
            arguments = ['developer', 'dvt', 'sysmon', 'process', 'monitor', 'process',
                         '--filter', f'name={game["process"]}', '--choose', 'last',
                         '--keep-monitoring', '--interval', '1000']
            for key in keys:
                arguments += ['--key', key]
            arguments += ['--udid', lockdown.udid]
            tasks.append(asyncio.create_task(command_stream('process', arguments, game['process'])))
        try:
            await asyncio.gather(*tasks)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description='Read available iPhone health and performance samples without changing settings.')
    parser.add_argument('--udid')
    args = parser.parse_args()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    task = loop.create_task(stream(args))
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, task.cancel)
    try:
        loop.run_until_complete(task)
    except asyncio.CancelledError:
        return 0
    except Exception as error:
        print(f'iPhone telemetry unavailable: {error}', file=sys.stderr)
        return 1
    finally:
        loop.run_until_complete(loop.shutdown_asyncgens())
        loop.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
