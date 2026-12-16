#!/usr/bin/env python3

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

# ==========================================
# CONFIGURATION
# ==========================================

CONFIG_DIR = Path("/home/jannik/Downloads/mullvad/")

PING_HOST = "1.1.1.1"
DOWNLOAD_URL = "https://speed.cloudflare.com/__down?bytes=5000000"

DOWNLOAD_SIZE = 5_000_000
DOWNLOAD_TIMEOUT = 20

# ==========================================
# COMMAND EXECUTION
# ==========================================

def run(cmd, timeout=12):
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout
        )
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return None


def nmcli(args, timeout=15, privileged=False):
    cmd = ["nmcli"] + args

    if privileged:
        cmd = ["sudo", "nmcli"] + args

    return run(cmd, timeout)


def authenticate():
    result = run(["sudo", "-v"], timeout=30)

    if not result or result.returncode:
        print("Could not authenticate sudo.")
        return False

    return True


# ==========================================
# NETWORKMANAGER
# ==========================================

def connections(active=False):

    cmd = ["-t", "-f", "NAME,TYPE", "connection", "show"]

    if active:
        cmd.append("--active")

    result = nmcli(cmd)

    if not result or result.returncode:
        return []

    profiles = []

    for line in result.stdout.splitlines():
        if ":" not in line:
            continue

        name, conn_type = line.rsplit(":", 1)
        name = name.replace(r"\:", ":")

        if conn_type == "wireguard":
            profiles.append(name)

    return profiles


def managed_profiles():
    return {file.stem for file in get_config_files()}


def managed_connections(active=False):
    managed = managed_profiles()
    return [
        name for name in connections(active)
        if name in managed
    ]


def disconnect_managed():
    for name in managed_connections(active=True):
        nmcli(
            ["connection", "down", "id", name],
            privileged=True
        )


def connect(name):
    result = nmcli(
        ["connection", "up", "id", name],
        timeout=20,
        privileged=True
    )

    return bool(result and result.returncode == 0)


def get_interface(name):
    result = nmcli([
        "-g", "GENERAL.DEVICES",
        "connection", "show",
        "--active", "id", name
    ])

    if not result:
        return None

    iface = result.stdout.strip().split("\n")[0]

    return iface if iface and iface != "--" else None


# ==========================================
# CONFIGURATION MANAGEMENT
# ==========================================

def get_config_files():
    if not CONFIG_DIR.is_dir():
        return []

    return sorted(CONFIG_DIR.glob("*.conf"))


def sync_configs(refresh=False):

    files = get_config_files()

    if not files:
        print(f"No .conf files found in {CONFIG_DIR}")
        return False

    print(f"\nFound {len(files)} configuration files.")

    existing = connections()

    imported = 0
    skipped = 0
    failed = 0

    print("\nImporting configurations:\n")

    for file in files:
        name = file.stem

        if refresh and name in existing:

            if name in connections(active=True):
                nmcli(
                    ["connection", "down", "id", name],
                    privileged=True
                )

            nmcli(
                ["connection", "delete", "id", name],
                privileged=True
            )

            existing = connections()

        if name not in existing:

            print(f"{name:<25}", end="", flush=True)

            result = nmcli([
                "connection", "import",
                "type", "wireguard",
                "file", str(file)
            ], timeout=20, privileged=True)

            if not result or result.returncode:
                print("FAILED")

                if result and result.stderr:
                    print(f"  {result.stderr.strip()}")

                failed += 1
                continue

            imported += 1
            existing = connections()

            print("IMPORTED")

        else:
            skipped += 1

        result = nmcli([
            "connection", "modify",
            "id", name,
            "connection.autoconnect", "no"
        ], privileged=True)

        if not result or result.returncode:
            print(f"WARNING: Could not disable autoconnect: {name}")
            failed += 1

    print("\n========== IMPORT SUMMARY ==========")
    print(f"Imported: {imported}")
    print(f"Already present: {skipped}")
    print(f"Failed: {failed}")
    print(f"Total WireGuard profiles: {len(connections())}")

    return len(managed_connections()) > 0


def remove_all_configs():

    names = managed_profiles()
    existing = connections()

    targets = [
        name for name in existing
        if name in names
    ]

    if not targets:
        print("No imported Mullvad profiles found.")
        return

    print(f"\nFound {len(targets)} Mullvad profiles.")

    for name in targets:
        print(f"  {name}")

    confirm = input(
        "\nDelete ALL these NetworkManager profiles? [y/N]: "
    ).strip().lower()

    if confirm != "y":
        print("Cancelled.")
        return

    active = connections(active=True)

    for name in targets:

        if name in active:
            nmcli(
                ["connection", "down", "id", name],
                privileged=True
            )

        result = nmcli(
            ["connection", "delete", "id", name],
            privileged=True
        )

        if result and result.returncode == 0:
            print(f"Removed: {name}")
        else:
            print(f"FAILED: {name}")

    print("\nMullvad cleanup completed.")
    print("Original .conf files were not deleted.")


# ==========================================
# BENCHMARK
# ==========================================

def probe(name):

    print(f"\nTesting {name}...", flush=True)

    disconnect_managed()

    if not connect(name):
        print("  CONNECTION FAILED")
        return None

    iface = get_interface(name)

    if not iface:
        print("  Interface unavailable")
        return None

    # Latency test

    ping = run([
        "ping", "-n", "-I", iface,
        "-c", "3", "-W", "2", PING_HOST
    ], timeout=8)

    latency = float("inf")
    loss = 100.0

    if ping:

        match = re.search(
            r"= [\d.]+/([\d.]+)/[\d.]+/[\d.]+ ms",
            ping.stdout
        )

        packet = re.search(
            r"([\d.]+)% packet loss",
            ping.stdout
        )

        if match:
            latency = float(match.group(1))

        if packet:
            loss = float(packet.group(1))

    # Download benchmark

    print("  Downloading 5 MB...", flush=True)

    download = run([
        "curl",
        "-L",
        "-sS",
        "--interface", iface,
        "--connect-timeout", "5",
        "--max-time", str(DOWNLOAD_TIMEOUT),
        "-o", "/dev/null",
        "-w", "%{size_download} %{speed_download}",
        DOWNLOAD_URL
    ], timeout=DOWNLOAD_TIMEOUT + 3)

    speed = 0.0
    downloaded = 0

    if download and download.returncode == 0:
        try:
            values = download.stdout.strip().split()

            downloaded = int(float(values[0]))
            bytes_per_second = float(values[1])

            speed = bytes_per_second * 8 / 1_000_000

        except (ValueError, IndexError):
            pass

    if downloaded != DOWNLOAD_SIZE:
        print(
            f"  INCOMPLETE DOWNLOAD: "
            f"{downloaded:,}/{DOWNLOAD_SIZE:,} bytes"
        )
        return None

    print(
        f"  {speed:.2f} Mbps | "
        f"{latency if latency != float('inf') else 'N/A'} ms | "
        f"{loss:.0f}% loss"
    )

    return {
        "name": name,
        "speed": speed,
        "latency": latency,
        "loss": loss
    }


# ==========================================
# RESTORE PREVIOUS CONNECTION
# ==========================================

def restore(original):

    disconnect_managed()

    for name in original:
        print(f"Restoring {name}...")

        if not connect(name):
            print(f"WARNING: Could not restore {name}")


# ==========================================
# MAIN
# ==========================================

def main():

    parser = argparse.ArgumentParser(
        description="Mullvad WireGuard Manager"
    )

    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Replace existing profiles matching config filenames"
    )

    parser.add_argument(
        "--remove-all",
        action="store_true",
        help="Remove all imported profiles managed by config folder"
    )

    args = parser.parse_args()

    if not all(
        shutil.which(x)
        for x in ["nmcli", "curl", "ping", "sudo"]
    ):
        print("Missing dependencies.")
        sys.exit(1)

    if not CONFIG_DIR.is_dir():
        print(f"Configuration folder not found: {CONFIG_DIR}")
        sys.exit(1)

    print("\n==============================")
    print("         WGManager")
    print("==============================")

    if not authenticate():
        sys.exit(1)

    if args.remove_all:
        remove_all_configs()
        return

    if not sync_configs(refresh=args.refresh):
        print("No WireGuard profiles available.")
        return

    # Country selection

    print("\n1. Germany 🇩🇪")
    print("2. All countries / servers")
    print("0. Exit")

    choice = input("\nSelect option: ").strip()

    if choice == "0":
        return

    elif choice == "1":
        prefix = "de-"
        country = "Germany"

    elif choice == "2":
        prefix = None
        country = "All countries / servers"

    else:
        print("Invalid selection.")
        return

    servers = managed_connections()

    if prefix:
        servers = [
            server for server in servers
            if server.startswith(prefix)
        ]

    if not servers:
        print(f"No servers found for {country}.")
        return

    original = managed_connections(active=True)

    print(f"\n{country}: {len(servers)} servers found.")
    print("Starting 5 MB benchmark...")

    results = []

    try:

        for i, server in enumerate(servers, 1):

            print(f"\n[{i}/{len(servers)}]", end=" ")

            result = probe(server)

            if result and result["speed"] > 0:
                results.append(result)

        if not results:
            print("\nNo working servers found.")
            restore(original)
            return

        # Sort by speed, then latency, then packet loss

        results.sort(
            key=lambda x: (
                x["speed"],
                -x["latency"],
                -x["loss"]
            ),
            reverse=True
        )

        print("\n========== RESULTS ==========")

        for item in results:

            latency = (
                f"{item['latency']:.1f} ms"
                if item["latency"] != float("inf")
                else "N/A"
            )

            print(
                f"{item['name']:<20} "
                f"{item['speed']:>8.2f} Mbps "
                f"{latency:>10} "
                f"{item['loss']:>5.0f}%"
            )

        fastest = results[0]

        print("\n========== WINNER ==========")
        print(f"Server: {fastest['name']}")
        print(f"Speed: {fastest['speed']:.2f} Mbps")

        if fastest["latency"] != float("inf"):
            print(f"Latency: {fastest['latency']:.1f} ms")
        else:
            print("Latency: N/A")

        confirm = input(
            "\nConnect to fastest server? [Y/n]: "
        ).strip().lower()

        if confirm in ("", "y", "yes"):

            disconnect_managed()

            print("\nConnecting...")

            if connect(fastest["name"]):
                print(f"Connected to {fastest['name']}!")
            else:
                print("Connection failed.")
                restore(original)

        else:
            print("Restoring previous connection.")
            restore(original)

    except KeyboardInterrupt:
        print("\nInterrupted. Restoring previous connection.")
        restore(original)


if __name__ == "__main__":
    main()
