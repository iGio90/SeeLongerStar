#!/usr/bin/env python3
"""Single frames of 180, 240 or 300 s with a Seestar S50 Pro, firmware 10.03.

    python3 seelongerstar.py 300
    python3 seelongerstar.py 300 --count 5 --gain 100 --host 192.168.1.50

It does NOT guide. Needs the official Seestar app on this Mac, or its Android file: --app Seestar.apk
"""
import argparse
import base64
import os
import sys
import time

import seestar_link as link

# seconds: (value of register 0x0328, seconds to ask the telescope for, seconds of real light)
TIMES = {180: ("08", 179.5, 178.9), 240: ("0b", 239.2, 238.6), 300: ("0e", 300.5, 298.2)}
HERE = os.path.dirname(os.path.abspath(__file__))
ON_SCOPE, ANSWER = "/dev/shm/slow_clock.sh", "/dev/shm/slow_clock.out"


def sign_in(host, app):
    for key in link.load_keys(app):
        scope = link.Telescope(host)
        try:
            scope.sign_in(key)
            return scope
        except link.Refused:
            scope.close()
    raise link.Problem("the telescope took none of the app's keys")


def check(scope):
    device = scope.call("get_device_state")["device"]
    if device.get("product_model") != "Seestar S50 Pro" or device.get("firmware_ver_string") != "10.03":
        raise link.Problem(f"made for the S50 Pro with firmware 10.03 only; this is {device.get('product_model')} "
                           f"with {device.get('firmware_ver_string')}")


def busy(scope):
    return scope.call("get_app_state")["capture"]["is_working"]


def value(scope, name):
    return scope.call("get_control_value", {"name": name})["value"]


def put(scope, name, number):
    scope.call("set_control_value", {"name": name, "val": int(number)})


def shell(scope, command):
    return scope.call("popen", {"cmd": f"({command}) 2>&1 | tr '\\n' ' '"}).strip()


def helper(scope, clock):
    """Starts slow_clock.sh on the telescope and waits until it is ready for the next exposure."""
    with open(os.path.join(HERE, "slow_clock.sh"), "rb") as file:
        script = base64.b64encode(file.read()).decode()
    shell(scope, f"echo {script} | base64 -d > {ON_SCOPE}; rm -f {ANSWER}; "
                 f"setsid sh {ON_SCOPE} {clock} > {ANSWER} 2>&1 < /dev/null & true")
    for _ in range(20):
        told = shell(scope, f"cat {ANSWER}")
        if told:
            break
        time.sleep(0.3)
    if told != "READY":
        raise link.Problem(f"not started: {told or 'the script on the telescope did not run'}")


def frame(scope, seconds):
    clock, ask, light = TIMES[seconds]
    if busy(scope):
        raise link.Problem("something else is using the camera")
    put(scope, "Exposure", ask * 1e6)
    helper(scope, clock)
    scope.call("start_exposure")
    began = time.monotonic()
    try:
        while not busy(scope) and time.monotonic() - began < 10:
            time.sleep(0.5)
        while busy(scope) and time.monotonic() - began < ask + 20:
            time.sleep(1)
    except BaseException:
        stop(scope)
        raise
    took = time.monotonic() - began
    told = shell(scope, f"cat {ANSWER}")
    if busy(scope):
        stop(scope)
        raise link.Problem(f"no frame after {took:.0f} s; stopped. The telescope said: {told}")
    if "OK" not in told or took < ask - 2:
        raise link.Problem(f"no long frame ({took:.0f} s). The telescope said: {told}")
    scope.call("save_image")
    print(f"saved: {light} s of light, {took:.0f} s in all", flush=True)
    time.sleep(5)


def stop(scope):
    scope.call("stop_exposure")
    for _ in range(20):
        if not busy(scope):
            return
        time.sleep(0.5)


def put_back(scope, page, old):
    """Each value by itself, so that one failure does not keep the others from going back. Returns what is still open."""
    left = []
    for name, number in old.items():
        try:
            put(scope, name, number)
            if value(scope, name) != number:
                left.append(f"{name} {number}")
        except Exception:
            left.append(f"{name} {number}")
    try:
        scope.call("set_page", [page])
        shell(scope, "pkill -f '[s]low_clock'")  # the brackets keep it from finding itself
        shell(scope, f"rm -f {ON_SCOPE} {ANSWER}")
    except Exception:
        left.append(f"page {page}")
    return left


def main():
    p = argparse.ArgumentParser(description="Single frames of 180, 240 or 300 s with a Seestar S50 Pro. No guiding.")
    p.add_argument("seconds", type=int, choices=sorted(TIMES))
    p.add_argument("--count", type=int, default=1)
    p.add_argument("--gain", type=int, help="default: as it is")
    p.add_argument("--host", default="SeeStar.local")
    p.add_argument("--app", default=link.APP_KEY, help="the Android app's file (default: the app on this Mac)")
    a = p.parse_args()
    scope = sign_in(a.host, a.app)
    try:
        check(scope)
        if busy(scope):
            raise link.Problem("the camera is working; end that first. Nothing was changed")
        page = scope.call("get_app_state")["page"]
        old = {name: value(scope, name) for name in ("Exposure", "Gain")}
        try:
            scope.call("set_page", ["preview"])
            if a.gain is not None:
                put(scope, "Gain", a.gain)
            for _ in range(a.count):
                frame(scope, a.seconds)
        finally:
            left = put_back(scope, page, old)
            if left:  # a second try over a new connection
                scope.close()
                try:
                    scope = sign_in(a.host, a.app)
                    left = put_back(scope, page, old)
                except Exception:
                    pass
            print(f"NOT put back: {', '.join(left)}. Restart the telescope." if left else "exposure, gain and page are back",
                  flush=True)
    finally:
        scope.close()


if __name__ == "__main__":
    try:
        main()
    except link.Problem as problem:
        sys.exit(f"error: {problem}")
    except KeyboardInterrupt:
        sys.exit("stopped")
