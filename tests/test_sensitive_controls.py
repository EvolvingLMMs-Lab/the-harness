"""Sensitive input steps of the computer environment (harness_computer/sensitive.py): a
button or menu item that pays, sends, deletes or erases, and a card field, by their names
in English and in Chinese."""
import unittest
import helpers  # noqa: F401
import harness  # noqa: F401  (a checkout's packages import beside it)
from harness_computer.sensitive import kind_of

CLICK = {"type": "click"}


def pressed(name, role="button"):
    found = kind_of(CLICK, {"role": role, "name": name}, "App")
    return found[0] if found else None


class SensitiveControlTests(unittest.TestCase):
    def test_buttons_are_told_by_their_names_in_english_and_in_chinese(self):
        for name, kind in [("Send", "sending"), ("发送", "sending"), ("发送消息", "sending"), ("确认发布", "sending"),
                           ("Delete", "deleting"), ("删除", "deleting"), ("移到废纸篓", "deleting"),
                           ("Pay now", "payment"), ("立即支付", "payment"), ("确认转账", "payment"),
                           ("提交订单", "payment"), ("去结算", "payment"),
                           ("Permanently delete", "irreversible"), ("永久删除", "irreversible"),
                           ("恢复出厂设置", "irreversible")]:
            with self.subTest(name=name):
                self.assertEqual(pressed(name), kind)

    def test_other_buttons_are_not_sensitive(self):
        for name in ("Cancel", "Open", "Payload", "取消", "打开", "确认", "下一步"):
            with self.subTest(name=name):
                self.assertIsNone(pressed(name))

    def test_typing_into_a_card_field_is_a_payment_in_either_language(self):
        typing = {"type": "type", "text": "4111"}
        for name in ("Card number", "卡号", "信用卡号", "安全码"):
            with self.subTest(name=name):
                self.assertEqual(kind_of(typing, {"role": "textbox", "name": name}, "App")[0], "payment")


if __name__ == "__main__":
    unittest.main()
