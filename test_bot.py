#!/usr/bin/env python3
"""
Test script: Verifikasi bot tanpa API key (paper trade simulation).
"""

import sys
import os
import json
sys.path.insert(0, os.path.dirname(__file__))

# Load config
import yaml
with open("config.yaml") as f:
    config = yaml.safe_load(f)

print("=" * 60)
print("  Tokocrypto Trading Bot — Test Mode")
print("=" * 60)

# Check config
print(f"\n📋 Konfigurasi:")
print(f"   Symbol:     {config['trading']['symbol']}")
print(f"   Trade size: ${config['trading']['trade_size']}")
print(f"   Strategy:   {config['strategy']['name']}")
print(f"   API Key:    {'✓ Set' if config['api']['key'] else '✗ BELUM SET'}")
print(f"   Secret:     {'✓ Set' if config['api']['secret'] else '✗ BELUM SET'}")

# Check dependencies
print(f"\n📦 Dependencies:")
deps_ok = True
try:
    import yaml
    print(f"   PyYAML:    ✓")
except ImportError:
    print(f"   PyYAML:    ✗ (install: pip install pyyaml)")
    deps_ok = False

try:
    import urllib.request
    print(f"   urllib:    ✓ (built-in)")
except ImportError:
    print(f"   urllib:    ✗")
    deps_ok = False

# Check API modules
print(f"\n📁 Modules:")
for mod in ["toko_api", "strategies", "risk_manager"]:
    try:
        __import__(mod)
        print(f"   {mod}.py: ✓")
    except ImportError as e:
        print(f"   {mod}.py: ✗ ({e})")
        deps_ok = False

# Check directories
print(f"\n📂 Struktur:")
for d in [".", "logs"]:
    exists = os.path.isdir(d)
    print(f"   {d}/: {'✓' if exists else '✗'}")

print(f"\n📄 Bot scripts:")
for f in ["bot.py", "toko_api.py", "strategies.py", "risk_manager.py", "config.yaml", "README.md"]:
    exists = os.path.isfile(f)
    print(f"   {f}: {'✓' if exists else '✗'}")

print(f"\n{'=' * 60}")
if config['api']['key'] and config['api']['secret'] and deps_ok:
    print("  ✅ SEMUA SIAP! Jalankan: python3 bot.py")
elif not deps_ok:
    print("  ⚠️  Install dependency: pip install pyyaml")
else:
    print("  ⚠️  Isi API key di config.yaml dulu")
    print("     Copy dari Tokocrypto → Profil → API Management")
print(f"{'=' * 60}")
