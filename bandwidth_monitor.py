#!/usr/bin/env python3
"""Monitor bandwidth server — notifikasi jika mendekati limit 500GB/bulan."""
import os
import json
from datetime import datetime

LIMIT_GB = 500
WARN_PERCENT = [80, 90, 95, 100]  # Kirim notifikasi di persentase ini
STATE_FILE = "/opt/data/bandwidth_state.json"

def read_bandwidth():
    """Baca RX/TX dari /proc/net/dev"""
    with open("/proc/net/dev") as f:
        for line in f:
            if "eth0:" in line:
                parts = line.split()
                rx = int(parts[1])   # bytes diterima
                tx = int(parts[9])   # bytes terkirim
                return rx, tx
    return 0, 0

def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE) as f:
            return json.load(f)
    return {}

def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)

def main():
    rx, tx = read_bandwidth()
    total_bytes = rx + tx
    total_gb = total_bytes / (1024**3)

    # Estimasi berdasarkan waktu server (uptime)
    with open("/proc/uptime") as f:
        uptime_sec = float(f.read().split()[0])

    # Bulan ini: asumsi restart awal bulan atau hitung dari awal
    state = load_state()
    
    # Jika tidak ada state sebelumnya atau sudah beda bulan, mulai baru
    now = datetime.now()
    month_key = now.strftime("%Y-%m")
    
    if state.get("month") != month_key:
        state = {
            "month": month_key,
            "start_rx": rx,
            "start_tx": tx,
            "start_time": now.isoformat(),
            "last_rx": rx,
            "last_tx": tx,
            "last_check": now.isoformat(),
            "notified": []
        }
        save_state(state)

    # Hitung total penggunaan bulan ini
    used_rx = rx - state["start_rx"]
    used_tx = tx - state["start_tx"]
    used_bytes = used_rx + used_tx
    used_gb = used_bytes / (1024**3)
    remaining_gb = LIMIT_GB - used_gb

    # Estimasi berdasarkan rata-rata harian
    days_elapsed = (now - datetime.fromisoformat(state["start_time"])).days + 1
    days_in_month = 30
    avg_per_day = used_gb / days_elapsed if days_elapsed > 0 else 0
    projected_total = avg_per_day * days_in_month
    days_left = days_in_month - days_elapsed

    # Persentase terpakai
    percent = (used_gb / LIMIT_GB) * 100

    # Cek apakah perlu notifikasi
    notified = state.get("notified", [])
    message = None

    for threshold in WARN_PERCENT:
        if percent >= threshold and threshold not in notified:
            if threshold >= 100:
                message = (
                    f"🚨 BANDWIDTH HABIS! 🚨\n\n"
                    f"Terpakai: {used_gb:.2f} GB / {LIMIT_GB} GB ({percent:.1f}%)\n"
                    f"Target 500 GB sudah terlampaui!\n\n"
                    f"📊 Rata-rata: {avg_per_day:.2f} GB/hari\n"
                    f"📈 Estimasi akhir bulan: {projected_total:.1f} GB\n"
                    f"⏱️ Hari ke-{days_elapsed}/30\n\n"
                    f"⚠️ Tindakan segera diperlukan!"
                )
            elif threshold == 95:
                message = (
                    f"🔴 BANDWIDTH KRITIS! 🔴\n\n"
                    f"Terpakai: {used_gb:.2f} GB / {LIMIT_GB} GB ({percent:.1f}%)\n"
                    f"Sisa: {remaining_gb:.1f} GB\n\n"
                    f"📊 Rata-rata: {avg_per_day:.2f} GB/hari\n"
                    f"📈 Estimasi akhir bulan: {projected_total:.1f} GB\n"
                    f"⏱️ Hari ke-{days_elapsed}/30\n\n"
                    f"⚠️ Sisa bandwidth sangat tipis!"
                )
            elif threshold == 90:
                message = (
                    f"🟡 BANDWIDTH WARNING — {percent:.1f}%\n\n"
                    f"Terpakai: {used_gb:.2f} GB / {LIMIT_GB} GB\n"
                    f"Sisa: {remaining_gb:.1f} GB\n\n"
                    f"📊 Rata-rata: {avg_per_day:.2f} GB/hari\n"
                    f"📈 Estimasi akhir bulan: {projected_total:.1f} GB\n"
                    f"⏱️ Hari ke-{days_elapsed}/30"
                )
            elif threshold == 80:
                message = (
                    f"🟡 BANDWIDTH — {percent:.1f}% terpakai\n\n"
                    f"Terpakai: {used_gb:.2f} GB / {LIMIT_GB} GB\n"
                    f"Sisa: {remaining_gb:.1f} GB\n\n"
                    f"📊 Rata-rata: {avg_per_day:.2f} GB/hari\n"
                    f"📈 Estimasi akhir bulan: {projected_total:.1f} GB\n"
                    f"⏱️ Hari ke-{days_elapsed}/30"
                )
            notified.append(threshold)
            break  # Kirim satu notifikasi per check

    # Update state
    state["last_rx"] = rx
    state["last_tx"] = tx
    state["last_check"] = now.isoformat()
    state["notified"] = notified
    save_state(state)

    if message:
        print(message)

if __name__ == "__main__":
    main()
