from hello_agents.trading.allocation import (
    is_allocation_context,
    looks_like_allocation_reply,
    pick_quick_actions,
)


def test_allocation_context():
    assert is_allocation_context("我有约 100 美元等值资产，适合配置哪些链上资产？")
    assert is_allocation_context("更激进配置")
    assert not is_allocation_context("查一下余额")


def test_allocation_reply_detection():
    reply = (
        "**分配摘要**\n| 档位 | 比例 | 方向 | 金额 |\n"
        "**风险/时长说明**\n保守可提高稳定币比例。\n"
        "**操作建议**\n1. 确认金额\n**免责声明**\n仅供参考。"
    )
    assert looks_like_allocation_reply(reply)


def test_pick_allocation_buttons():
    actions = pick_quick_actions("怎么配置资产", "")
    assert any(a["id"] == "view_allocation" for a in actions)
    default = pick_quick_actions("你好", "")
    assert any(a["id"] == "deposit_qr" for a in default)
