import curses

from srvctl.forms import Checklist, Choice, Form, TextField


def test_checklist_skips_disabled_on_toggle():
    cl = Checklist([("sdb", True, ""), ("sda", False, "system disk"), ("sdc", True, "")])
    cl.toggle()
    cl.move(1)
    cl.toggle()  # disabled: no-op
    cl.move(1)
    cl.toggle()
    assert cl.chosen() == ["sdb", "sdc"]
    cl.move(-2)
    cl.toggle()
    assert cl.chosen() == ["sdc"]


def test_checklist_move_clamps():
    cl = Checklist([("sdb", True, ""), ("sdc", True, "")])
    cl.move(-5)
    assert cl.cursor == 0
    cl.move(9)
    assert cl.cursor == 1
    assert Checklist([]).chosen() == []


def test_choice_default_and_wrap():
    ch = Choice(["ext4", "xfs", "none"], "xfs")
    assert ch.value == "xfs"
    ch.move(1)
    assert ch.value == "none"
    ch.move(1)
    assert ch.value == "ext4"
    ch.move(-1)
    assert ch.value == "none"


def test_textfield_edit_and_limit():
    tf = TextField(limit=5)
    for ch in "/srv/data":
        tf.key(ord(ch))
    assert tf.value == "/srv/"
    tf.key(127)
    tf.key(curses.KEY_BACKSPACE)
    tf.key(8)
    assert tf.value == "/s"
    tf.key(10)  # not printable: ignored
    assert tf.value == "/s"


def test_form_hidden_field_skipped():
    fs = Choice(["ext4", "xfs", "none"], "none")
    form = Form([("level", Choice(["raid1"], "raid1")), ("fs", fs), ("mount", TextField("/srv")),
                 ("go", Choice(["yes"], "yes"))])
    form.visible = lambda name: not (name == "mount" and fs.value == "none")
    form.next()
    assert form.focus == "fs"
    form.next()
    assert form.focus == "go"
    form.prev()
    assert form.focus == "fs"
    assert "mount" not in form.values()
    fs.move(-2)
    assert form.values()["mount"] == "/srv"
    assert form.values()["fs"] == "ext4"
