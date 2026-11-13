"""Offline MCP compatibility tests. Never starts network transport or pushes."""

import asyncio
import os
import sys
import unittest.mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

import mcp_servers.push_server as push_server
import mcp_servers.search_server as search_server
from mcp_servers.compat import FastMCP


def test_server_imports():
    print("\n[test] MCP server imports")
    assert search_server.mcp is not None
    assert push_server.mcp is not None
    assert FastMCP is not None
    print(f"  [PASS] compatibility class={FastMCP.__name__}")


def test_search_falls_back_without_network():
    print("\n[test] search mock fallback without network")

    async def no_network(query, max_results):
        return []

    with unittest.mock.patch.object(search_server, "_search_bing", side_effect=no_network):
        result = asyncio.run(search_server.search("离线测试", max_results=3))

    assert len(result) == 3
    assert all(item["source"] == "mock" for item in result)
    print("  [PASS] search returned deterministic mock data")


def test_push_server_import_does_not_write_queue():
    print("\n[test] push server import has no side effects")
    queue_path = push_server.DEFAULT_QUEUE_PATH
    before = os.path.getsize(queue_path) if os.path.exists(queue_path) else None
    import importlib
    importlib.reload(push_server)
    after = os.path.getsize(queue_path) if os.path.exists(queue_path) else None
    assert before == after
    print("  [PASS] import did not modify notification queue")


def main():
    tests = [
        test_server_imports,
        test_search_falls_back_without_network,
        test_push_server_import_does_not_write_queue,
    ]
    passed = 0
    failed = 0
    for test in tests:
        try:
            test()
            passed += 1
        except Exception as exc:
            failed += 1
            print(f"  [FAIL] {test.__name__}: {exc}")
    print(f"\n结果: {passed} 通过, {failed} 失败, 共 {len(tests)} 项")
    return failed == 0


if __name__ == "__main__":
    sys.exit(0 if main() else 1)
