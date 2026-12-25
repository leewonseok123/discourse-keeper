import gc
import tempfile
import threading
import time
import tkinter as tk
import tkinter.font
import unittest
from concurrent import futures
from pathlib import Path
from unittest import mock

from fake import Forum as Pretend, error, img, with_pictures
from forumkeeper import keeper as module
from forumkeeper import system
from forumkeeper.forum import ForumError, Problem
from forumkeeper.keeper import Keeper
from forumkeeper.saved import Library, Saved
from forumkeeper.texts import TEXTS, Say
from forumkeeper.web import Web, CannotWrite
from forumkeeper.window import Button, Window


class Texts(unittest.TestCase):
    def test_both_languages_fill_in_the_same_things(self):
        import string
        fields = lambda text: {name for _, name, _, _ in string.Formatter().parse(text) if name}
        for key, (english, korean) in TEXTS.items():
            if key != "with_replies":           # the Korean one counts topics by their number alone
                self.assertEqual(fields(english), fields(korean), key)

    def test_times_are_round_and_generous(self):
        say = Say("en")
        self.assertEqual([say.time(m) for m in (0.2, 1.4, 6, 46, 65, 130)], ["about a minute", "about 2 minutes", "about 10 minutes", "about an hour", "about an hour", "about 3 hours"])

    def test_says_that_what_is_saved_stays_when_saving_stops(self):
        say = Say("en")
        self.assertEqual(say.problem(Problem.BLOCKED, "Crossout", saving=True), "Crossout is not letting this program in right now. What you already saved is still here. Try again in a few hours.")
        self.assertEqual(Say("ko").problem(Problem.BLOCKED, "Crossout", saving=True), "Crossout에서 지금 이 프로그램의 접속을 막고 있습니다. 이미 저장한 것은 그대로 있습니다. 몇 시간 뒤에 다시 해 보세요.")
        for problem in (Problem.NO_ANSWER, Problem.TROUBLE, Problem.NOT_A_FORUM, Problem.NEEDS_LOGIN, Problem.BLOCKED, Problem.NOT_FOUND, Problem.NO_SUCH_PERSON):
            self.assertIn("already saved is still here", say.problem(problem, "Crossout", saving=True), problem)
            self.assertNotIn("already saved", say.problem(problem, "Crossout"), problem)        # after a search
            self.assertIn("그대로 있습니다", Say("ko").problem(problem, "Crossout", saving=True), problem)

    def test_warns_of_what_may_not_work_for_long_and_claims_no_more_than_it_knows(self):
        en, ko = Say("en"), Say("ko")
        self.assertTrue(en("public_only").endswith("Do it soon: it may stop working once the forum is read-only. It holds only what you wrote."))
        self.assertTrue(ko("public_only").endswith("포럼이 읽기 전용이 되면 안 될 수 있으니 서두르세요. 내가 쓴 것만 들어 있습니다."))
        self.assertIn("once the forum is read-only", en("hidden", name="x"))
        self.assertIn("읽기 전용", ko("hidden", name="x"))
        self.assertEqual(en("deleted", files=en.files(1)), "1 picture or file no longer at the original address")
        self.assertEqual(ko("deleted", files=ko.files(1)), "사진이나 파일 1개는 원래 주소에 없어 받지 못함")
        self.assertEqual(ko("nothing_there"), "포럼이 이 페이지를 보여 주지 않습니다. 삭제됐거나 일부 사람에게만 보이는 페이지일 수 있습니다.")
        self.assertEqual((en("icon"), ko("icon")), ("Desktop icon for your saved posts", "저장한 글 아이콘을 바탕 화면에 만들기"))

    def test_explains_a_full_disk(self):
        for cause in (OSError(28, "No space left on device"), __import__("sqlite3").OperationalError("database or disk is full")):
            self.assertIn("C: is full", Say("en").problem(CannotWrite(cause), "", "C:"))


class Clicking(unittest.TestCase):
    def forget_window(self):
        self.__dict__.pop("window", None)
        gc.collect()

    def setUp(self):
        self.addCleanup(self.forget_window)         # last of all: Tk has to be freed by the thread that made it, or it ends the process
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        pretend = with_pictures(lambda path: error(404) if path.startswith("/gone/") else time.sleep(0.02) if path.startswith("/t/") else None)
        for i in range(1, 31):
            pretend.topic(i, f"Tank {i}", 2, author="Ninja", text=lambda n: img("/img/a.png") if n == 1 else img("/gone/b.png"))
        pretend.topic(40, "Not mine", 5, author="bob")
        self.failing, usual = set(), pretend.first

        def first(path):
            if path.startswith("/t/41/posts.json"):         # deleted while we read: the forum does not show the last two
                pretend.deleted.update((4100021, 4100022))
            return error(500) if path.split("?")[0] in self.failing else usual(path)
        pretend.first, self.pretend = first, pretend
        self.server = pretend.start()
        self.addCleanup(self.server.close)
        patch = mock.patch.dict(module.FORUMS, {self.server.address: "War Thunder"}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.keeper = Keeper(Library(self.root / "Saved"), Web(page_gap=0, file_gap=0, backoff=0.005))
        self.addCleanup(self.keeper.close)
        try:
            with mock.patch.object(tk.Tk, "deiconify"):         # nothing on the screen
                self.window = Window(self.keeper, system.Settings(self.root / "settings.json"), "en")
        except tk.TclError as e:
            self.skipTest(f"no screen: {e}")
        self.addCleanup(self.window.root.destroy)
        self.window.root.report_callback_exception = self.fail_with
        self.errors = []

    def fail_with(self, kind, e, trace):
        self.errors.append(e)

    def wait(self, until, seconds=15):
        end = time.time() + seconds
        while not until():
            self.window.root.update()
            self.assertEqual(self.errors, [])
            self.assertLess(time.time(), end, "waited too long: " + self.text())
            time.sleep(0.005)

    def everything(self, kind=tk.Widget):
        todo = [self.window.scroller.inside]
        while todo:
            w = todo.pop(0)
            todo += w.winfo_children()
            if isinstance(w, kind) and w.winfo_manager():
                yield w

    def text(self):
        return "\n".join(w["text"] for w in self.everything(tk.Label))

    def press(self, name):
        self.push(name)
        self.settle()

    def push(self, name):
        next(b for b in self.everything(Button) if b.text == name).press()

    def settle(self):
        """Until what the buttons started is done."""
        self.wait(lambda: not self.window.busy)

    def held(self, lock):
        """Another thread keeps the lock, as the saving thread may. For 3 seconds at most, so that a window that waits for it does not hang the test."""
        taken, free = threading.Event(), threading.Event()

        def hold():
            with lock:
                taken.set()
                free.wait(3)
        thread = threading.Thread(target=hold)
        thread.start()
        taken.wait()
        self.addCleanup(thread.join)
        self.addCleanup(free.set)
        return free

    def saved_topic(self):
        self.find(self.server.address + "/t/x/40")
        self.press("Save")
        saved = self.keeper.library.all[0]
        self.wait(lambda: "5 posts" in self.text())
        return saved

    def at_once(self, does):
        start = time.monotonic()
        does()
        self.assertLess(time.monotonic() - start, 1, "the window waited")

    def test_open_writes_the_page_beside_the_window_and_opens_it_once(self):
        saved = self.saved_topic()
        (saved.folder / "index.html").unlink()
        free = self.held(saved._writing)
        with mock.patch("forumkeeper.system.open_page") as opened:
            self.at_once(lambda: self.push("Open"))
            self.at_once(lambda: self.push("Open"))
            opened.assert_not_called()
            free.set()
            self.settle()
        opened.assert_called_once_with(saved.folder / "index.html")
        self.assertTrue((saved.folder / "index.html").exists())

    def test_save_and_pause_do_not_wait_in_the_window(self):
        self.find("Ninja")
        free = self.held(self.keeper._change)
        self.at_once(lambda: self.push("Save"))
        free.set()
        self.wait(lambda: "of 31 topics" in self.text())
        free = self.held(self.keeper._change)
        self.at_once(lambda: self.push("Pause"))
        free.set()
        self.wait(lambda: "Paused." in self.text())
        free = self.held(self.keeper._change)
        self.at_once(lambda: self.push("Continue"))
        free.set()
        self.wait(lambda: "of 31 topics" in self.text())

    def test_removing_and_the_icon_do_not_wait_in_the_window(self):
        saved = self.saved_topic()
        free = self.held(self.keeper.library.lock)
        with mock.patch("forumkeeper.system.make_shortcut") as made:
            self.at_once(self.window.make_icon)
            made.assert_not_called()
            free.set()
            self.settle()
        made.assert_called_once()
        free = self.held(self.keeper.library.lock)
        with mock.patch("forumkeeper.window.messagebox.askokcancel", return_value=True) as asked, mock.patch("forumkeeper.system.recycle", return_value=True) as recycled:
            self.at_once(lambda: self.window.recycle(saved))
            self.at_once(lambda: self.window.recycle(saved))
            free.set()
            self.settle()
        self.assertEqual((asked.call_count, recycled.call_count), (1, 1))
        self.assertEqual(self.window.rows, {})

    def test_what_stayed_after_all_can_still_be_used(self):
        saved = self.saved_topic()
        with mock.patch("forumkeeper.window.messagebox.askokcancel", return_value=True), mock.patch("forumkeeper.window.messagebox.showerror") as shown, mock.patch("forumkeeper.system.recycle", return_value=False):
            self.window.recycle(saved)
            self.settle()
        shown.assert_called_once()
        self.assertIs(self.window.rows[saved.folder].saved, self.keeper.library.all[0])

    def test_an_update_from_the_card_shows_in_the_row_however_quick_it_is(self):
        saved = self.saved_topic()
        self.find(self.server.address + "/t/x/40")
        self.pretend.topic(40, "Not mine", 7, author="bob")
        self.push("Update")
        self.all_done_before_the_window_looks()
        self.wait(lambda: "7 posts" in self.window.rows[saved.folder].info["text"])

    def test_an_update_that_has_to_wait_says_so_and_can_be_paused(self):
        saved = self.saved_topic()
        self.keeper.look_again = 0.05
        usual, self.pretend.first = self.pretend.first, lambda path: error(500)
        self.keeper.start(saved, update=True)
        self.wait(lambda: TEXTS["away"][0] in self.text())
        self.press("Pause")
        self.wait(lambda: "Update paused. What was saved before is still here." in self.text())
        row = self.window.rows[saved.folder]
        self.assertEqual(self.buttons_of(row), ["Continue", "Open", "More"])
        self.assertNotIn("of 1 topic saved", self.text())
        self.pretend.first = usual
        self.press("Continue")                              # goes on as an update, not as something half saved
        self.wait(lambda: row.shown == "done" and "5 posts" in row.info["text"])

    def buttons_of(self, widget):
        todo, found = [widget], []
        while todo:
            w = todo.pop(0)
            todo[:0] = w.winfo_children()           # in the order they stand in
            if isinstance(w, Button):
                found.append(w.text)
        return found

    def with_counts(self, **changed):
        real = Saved.counts
        return mock.patch.object(Saved, "counts", lambda saved: {**real(saved), **changed})

    def row_text(self, saved, **counts):
        row = self.window.rows[saved.folder]
        with self.with_counts(**counts):
            row.shown = None
            row.update()
        return row.info["text"]

    def test_says_what_is_only_small_and_that_files_are_among_the_lost(self):
        saved = self.saved_topic()
        lines = self.row_text(saved, small=2, deleted=1, unreached=2).split("\n")
        self.assertEqual(lines[1:], ["1 picture or file no longer at the original address", "2 pictures or files not fully downloaded yet", "2 pictures only in a small version"])      # one to a line, to be read
        self.assertIn("1 picture only in a small version", self.row_text(saved, small=1))
        self.assertNotIn("small version", self.row_text(saved, small=0))
        self.assertEqual((Say("ko")("unreached", files=Say("ko").files(2)), Say("ko")("small", pictures=Say("ko").pictures(2))), ("사진이나 파일 2개는 아직 제대로 받지 못함", "사진 2장은 작은 크기로만 저장함"))

    def test_in_a_narrow_row_the_buttons_go_under_the_words(self):
        saved = self.saved_topic()
        row = self.window.rows[saved.folder]
        for width, side in ((self.window.style.px(460), "bottom"), (self.window.style.px(700), "right"), (1, "right")):     # 1: nothing is laid out yet
            with mock.patch.object(row.inner, "winfo_width", return_value=width):
                row.place_buttons()
            self.assertEqual(row.buttons.pack_info()["side"], side, width)
            self.assertEqual(row.inner.pack_slaves()[0], row.buttons)           # or the words would take the room first

    def test_nothing_read_is_not_called_saved_and_not_offered_to_open(self):
        with mock.patch("forumkeeper.savejob.SaveJob._run", side_effect=ForumError(Problem.BLOCKED)):
            self.find(self.server.address + "/t/x/40")
            self.press("Save")
            self.wait(lambda: "What you already saved is still here." in self.text())
            row = next(iter(self.window.rows.values()))
            self.assertEqual(self.buttons_of(row), ["Try again", "More"])
            self.find(self.server.address + "/t/x/40")
            self.assertEqual(self.buttons_of(self.card())[0], "Try again")
            self.assertNotIn("Open", self.buttons_of(self.card()))
            self.assertIn("It is not finished yet.", self.card().takes["text"])

    def test_a_copy_with_nothing_in_it_is_not_called_saved(self):
        self.saved_topic()
        with self.with_counts(read=0):
            self.find(self.server.address + "/t/x/40")
        self.assertEqual(self.buttons_of(self.card())[0], "Save")
        self.assertNotIn("Open", self.buttons_of(self.card()))
        self.assertNotIn("You saved this on", self.card().takes["text"])

    def test_a_save_that_could_read_nothing_offers_to_try_again(self):
        self.find(f"{self.server.address}/t/x/1 {self.server.address}/t/x/2")
        self.failing.update(("/t/1.json", "/t/2.json"))
        self.press("Save")
        row = next(iter(self.window.rows.values()))
        self.wait(lambda: row.shown in ("trouble", "done"))
        self.assertEqual(self.buttons_of(row), ["Try again", "More"])

    @unittest.skipUnless(system.WINDOWS, "a drive that is not there")
    def test_a_folder_on_a_drive_that_is_not_there_is_explained(self):
        saved = self.saved_topic()
        gone = Path(next(f"{d}:/" for d in "QRSTUVWXYZ" if not Path(f"{d}:/").exists())) / "Saved"
        here = self.keeper.library.root, saved.folder
        menu = [w for w in self.window.rows[saved.folder].winfo_children() if isinstance(w, tk.Menu)][-1]
        with mock.patch("forumkeeper.window.messagebox.showwarning") as warned, mock.patch("forumkeeper.system.open_folder") as opened:
            self.keeper.library.root = gone
            self.window.open_folder()
            saved.folder = gone / "one"
            menu.invoke(TEXTS["open_folder"][0])
            self.window.open(saved)
            self.keeper.library.root, saved.folder = here
        self.assertEqual([c.args[1].split(" is not there")[0] for c in warned.call_args_list], [f"The folder {gone}"] + 2 * [f"The folder {gone / 'one'}"])
        opened.assert_not_called()

    def all_done_before_the_window_looks(self):
        futures.wait(self.window.busy.values())
        while self.keeper.now or self.keeper.queue:
            time.sleep(0.01)

    def test_after_an_update_says_which_topics_could_not_be_read_again(self):
        self.find(f"{self.server.address}/t/x/1 {self.server.address}/t/x/2")
        self.press("Save")
        row = self.window.rows[self.keeper.library.all[0].folder]
        self.wait(lambda: row.shown == "done")
        self.failing.add("/t/2.json")
        [w for w in row.winfo_children() if isinstance(w, tk.Menu)][-1].invoke(TEXTS["update_long"][0])
        self.all_done_before_the_window_looks()         # an update can be quicker than the window looks
        self.wait(lambda: "1 topic could not be read" in self.text())
        self.assertIn("Try again", [b.text for b in self.everything(Button)])

    def test_a_button_that_fails_says_so_every_time_but_what_repeats_by_itself_only_once(self):
        self.window.root.report_callback_exception = self.window._crash
        with mock.patch("forumkeeper.window.messagebox.showerror") as shown, mock.patch.object(self.window, "copy"):
            saved = self.saved_topic()
            with mock.patch("forumkeeper.system.open_page", side_effect=OSError("no browser")):
                for times in (1, 2):
                    self.push("Open")
                    self.wait(lambda: shown.call_count == times)
            shown.reset_mock()
            with mock.patch.object(self.window, "_show_list", side_effect=RuntimeError("same again")):
                end = time.monotonic() + 1
                self.wait(lambda: time.monotonic() > end)
            shown.assert_called_once()

    def find(self, text):
        self.window.find(text)
        self.wait(lambda: self.window.answered)

    def test_from_a_name_to_the_page(self):
        self.find("ninja")                  # the forum writes it with a capital letter
        self.assertIn("War Thunder forum · 30 topics", self.text())
        self.assertIn("Also save 2 replies in 1 topic that others started", self.text())
        self.press("Save")
        self.assertEqual(self.window.field.get(), "")
        self.wait(lambda: "of 31 topics" in self.text())
        self.press("Pause")
        self.wait(lambda: "Paused." in self.text())
        self.press("Continue")
        self.wait(lambda: "no longer at the original address" in self.text())
        self.assertIn("30 topics · 2 replies · 30 pictures\n30 pictures or files no longer at the original address", self.text())
        with mock.patch("forumkeeper.system.open_page") as opened:
            self.press("Open")
        self.assertTrue(opened.call_args[0][0].exists())
        self.find("Ninja")
        self.assertIn("You saved this on", self.text())
        self.press("Update")
        self.wait(lambda: not self.keeper.now and not self.keeper.queue)

    def test_explains_what_it_did_not_find(self):
        base = self.server.address
        for typed, words in (("red baron", "No public posts by “red baron” on these forums: War Thunder."), (base + "/u/nobody", "The forum does not show what nobody has written."), (base + "/search?q=x", "This is the address of a whole forum"),
                             ("https://", "Type a username"), (base + "/t/999", "The forum does not show this page.")):
            self.find(typed)
            self.assertIn(words, self.text())

    def test_says_how_many_posts_the_forum_did_not_show(self):
        self.pretend.topic(41, "Long one", 22, author="carol")
        self.find(self.server.address + "/t/x/41")
        self.press("Save")
        self.wait(lambda: "\n2 posts not shown by the forum, so not saved" in self.text())

    def test_says_quietly_under_the_cards_where_the_name_has_nothing(self):
        other = Pretend().start()
        self.addCleanup(other.close)
        module.FORUMS[other.address] = "Enlisted"           # the patch of setUp takes it away again
        self.find("Ninja")
        note = next(w for w in self.everything(tk.Label) if w["text"] == "Nothing public by this name on: Enlisted.")
        self.assertEqual(note["fg"], self.window.style.colors["muted"])
        self.assertEqual(note.master.pack_slaves()[-1], note)           # under the cards
        self.assertGreater(len(note.master.pack_slaves()), 1)
        self.press("Save")
        self.assertNotIn("Nothing public", self.text())

    def card(self):
        return next(iter(self.window.cards.values()))

    def takes_and_saves_replies(self):
        self.find("Ninja")
        self.assertTrue(self.card().replies.winfo_manager())
        return self.card()

    def test_replies_are_included_unless_somebody_says_no(self):
        with mock.patch.object(module.Found, "minutes", lambda found, replies: 8 if replies else 1):
            card = self.takes_and_saves_replies()
            self.assertTrue(card.replies.on)
            self.assertIn("Takes about 10 minutes", self.text())
            card.replies._turn()
            self.wait(lambda: "Takes about a minute" in self.text())
            card.replies._turn()
            self.wait(lambda: "Takes about 10 minutes" in self.text())
            card.replies._turn()
        self.press("Save")
        saved = self.keeper.library.all[0]
        self.assertFalse(saved.about["replies"])
        self.wait(lambda: self.keeper.state(saved) == "done")

        card = self.takes_and_saves_replies()               # offered again, because they are not there
        self.assertIn("Update also adds 2 replies in 1 topic that others started", self.text())
        self.press("Update")
        self.assertTrue(saved.about["replies"])
        self.wait(lambda: self.keeper.state(saved) == "done" and "2 replies" in self.text())

        self.find("Ninja")
        self.assertFalse(self.card().replies.winfo_manager())         # they are there now

    def test_save_before_the_replies_are_counted_includes_them(self):
        self.window.find("Ninja")
        self.wait(lambda: self.window.cards)
        self.card().save()
        self.settle()
        self.assertTrue(self.keeper.library.all[0].about["replies"])

    def test_a_topic_is_not_saved_with_replies(self):
        self.find(self.server.address + "/t/x/40")
        self.press("Save")
        self.assertFalse(self.keeper.library.all[0].about["replies"])

    def test_everything_by_the_author_of_a_topic(self):
        self.find(self.server.address + "/t/x/40")
        self.assertIn("by bob · 5 posts", self.text())
        self.press("Everything by bob")
        self.wait(lambda: self.window.answered)
        self.assertIn("1 topic ·", self.text())

    def test_shows_why_it_stopped_and_keeps_the_name_of_the_user_out_of_reports(self):
        with mock.patch("forumkeeper.savejob.SaveJob._run", side_effect=RuntimeError(f"odd thing in {Path.home()}")):
            self.find(self.server.address + "/t/x/40")
            self.press("Save")
            self.wait(lambda: "Something went wrong" in self.text())
        with mock.patch.object(self.window, "copy") as copy:
            self.press("Copy details")
        self.assertIn("odd thing in ~", copy.call_args[0][0])
        self.assertNotIn(str(Path.home()), copy.call_args[0][0])
        self.press("Try again")
        self.wait(lambda: "5 posts" in self.text())

    def save_two_topics_while_failing(self, path, words):
        self.find(f"{self.server.address}/t/x/1 {self.server.address}/t/x/2")
        self.failing.add(path)
        self.press("Save")
        self.wait(lambda: words in self.text())
        self.assertEqual([b.text for b in self.everything(Button) if b.text in ("Try again", "Open")], ["Try again", "Open"])
        self.failing.clear()
        self.press("Try again")
        self.wait(lambda: "2 topics · " in self.text() and words not in self.text())
        self.assertEqual([b.text for b in self.everything(Button) if b.text in ("Try again", "Open")], ["Open"])

    def test_says_which_topics_could_not_be_read_and_offers_to_try_again(self):
        self.save_two_topics_while_failing("/t/2.json", "1 topic could not be read")

    def test_offers_to_try_again_for_pictures_that_did_not_come(self):
        self.save_two_topics_while_failing("/img/a.png", "not fully downloaded yet")

    def test_does_not_say_it_is_saved_before_it_is(self):
        with mock.patch("forumkeeper.savejob.SaveJob._run", side_effect=ForumError(Problem.BLOCKED)):
            self.find(self.server.address + "/t/x/40")
            self.press("Save")
            self.wait(lambda: "What you already saved is still here." in self.text())
            self.find(self.server.address + "/t/x/40")
            self.assertNotIn("You saved this on", self.text())
            self.assertIn("It is not finished yet.", self.text())

    def test_a_long_folder_path_is_shortened_in_the_middle(self):
        self.keeper.library.root = self.root / ("a long folder name " * 8) / "the end"
        where = self.window.where
        with mock.patch.object(where, "winfo_width", return_value=300):         # a window that is not on the screen lays nothing out
            self.window._show_folder()
        self.assertIn("…", where["text"])
        self.assertTrue(where["text"].startswith(str(self.root)[:3]) and where["text"].endswith("end"), where["text"])
        self.assertLessEqual(tk.font.nametofont(where["font"]).measure(where["text"]), 300)

    def reachable_buttons(self):
        todo, found = [self.window.root], []
        while todo:
            w = todo.pop()
            todo += [c for c in w.winfo_children() if c.winfo_manager()]
            if isinstance(w, Button):
                found.append(w.text)
        return found

    def test_the_window_stays_alive_while_closing(self):
        ticks, closed, close = [], [], self.keeper.close

        def slow():
            time.sleep(1)
            close()
            closed.append(True)

        def tick():
            ticks.append(1)
            self.window.root.after(50, tick)

        with mock.patch.object(self.keeper, "close", slow), mock.patch.object(self.window.root, "destroy") as destroy:
            tick()
            start = time.monotonic()
            self.window.close()
            self.window.close()             # the X pressed once more
            self.assertLess(time.monotonic() - start, 0.5)
            self.assertEqual(self.reachable_buttons(), [])
            self.assertNotEqual(self.window.root.title(), "Forum Keeper")       # so that a new start does not take this window for an open program
            destroy.assert_not_called()
            self.wait(lambda: destroy.called)
        self.assertEqual(closed, [True])
        destroy.assert_called_once()
        self.assertGreater(len(ticks), 10)


if __name__ == "__main__":
    unittest.main()
