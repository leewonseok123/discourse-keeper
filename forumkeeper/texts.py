"""Everything the window says, in English and Korean."""

from __future__ import annotations

from datetime import datetime

from .forum import ForumError, Problem
from .web import CannotWrite

TEXTS = {
    "title": ("Keep forum posts on your PC", "포럼 글을 내 PC에 저장"),
    "ask": ("Your username on the forum, or a link", "포럼 닉네임 또는 링크(주소)"),
    "example": ("For example Ninja27, or https://forum.warthunder.com/t/... You do not have to log in.", "예: Ninja27 또는 https://forum.warthunder.com/t/... 로그인은 필요 없습니다."),
    "find": ("Find", "찾기"), "paste": ("Paste", "붙여넣기"), "cut": ("Cut", "잘라내기"), "copy": ("Copy", "복사"),
    "looking": ("Looking…", "찾는 중…"),
    "looking_n": ("Looking… {topics} so far", "찾는 중… 지금까지 {topics}"),
    # What was found
    "forum": ("{name} forum", "{name} 포럼"),
    "from_to": ("{first} to {last}", "{first} ~ {last}"),
    "newest": ("Newest: {titles}", "최근 글: {titles}"),
    "quoted": ("“{title}”", "‘{title}’"),
    "by": ("by {name}", "작성자 {name}"),
    "links": ("{topics} from your links", "링크로 모은 {topics}"),
    "public_only": ("Only what everyone can see is saved. For private messages and for suggestions that still wait for approval, use the forum’s own export: log in there, then Preferences, Account, Request Archive. Do it soon: it may stop working once the forum is read-only. It holds only what you wrote.",
                    "누구나 볼 수 있는 글만 저장합니다. 쪽지나 아직 승인을 기다리는 제안은 포럼의 내보내기 기능으로 받으세요. 포럼에 로그인한 뒤 Preferences, Account, Request Archive 순서로 누르면 됩니다. 포럼이 읽기 전용이 되면 안 될 수 있으니 서두르세요. 내가 쓴 것만 들어 있습니다."),
    "takes": ("Takes {time}, pictures included", "사진까지 저장하는 데 {time} 걸립니다"),
    "with_replies": ("Also save {replies} in {topics} that others started ({time} more)", "다른 사람 글 {n}개에 단 {replies}도 저장 ({time} 추가)"),
    "add_replies": ("Update also adds {replies} in {topics} that others started ({time} more)", "업데이트하면 다른 사람 {topics}에 단 {replies}도 저장 ({time} 추가)"),
    "counting": ("Still counting…", "아직 세는 중…"),
    "save": ("Save", "저장하기"),
    "saved_on": ("You saved this on {date}.", "{date}에 저장했습니다."),
    "started_on": ("You started saving this on {date}. It is not finished yet.", "{date}에 저장을 시작했지만 아직 다 저장하지 못했습니다."),
    "all_by": ("Everything by {name}", "{name}의 글 모두 보기"),
    "one_tag": ("Only one tag", "태그 하나만"),
    "name_it": ("Name", "이름"),
    # Why nothing was found
    "nobody": ("No public posts by “{name}” on these forums: {forums}.\nEither nobody there has this name, or the profile is hidden. Your username there can differ from your name in the game. It is shown above each of your posts; type it with the same capital letters. The surest way: open one of your topics in your browser, copy the address at the top and paste it here.",
               "‘{name}’ 님의 공개된 글을 찾지 못했습니다. 찾아본 포럼: {forums}\n없는 닉네임이거나 프로필을 숨긴 경우입니다. 포럼 닉네임은 게임 닉네임과 다를 수 있고, 포럼에 쓴 내 글 위에 나옵니다. 대문자와 소문자도 거기 보이는 그대로 넣으세요. 가장 확실한 방법은 내가 쓴 글을 열고 브라우저 맨 위 주소를 복사해 여기에 붙여 넣는 것입니다."),
    "nobody_on": ("Nothing public by this name on: {forums}.", "이 닉네임의 공개된 글이 없는 포럼: {forums}"),
    "hidden": ("The forum does not show what {name} has written. Either the profile is hidden, or nobody has this name.\nIf it is yours, make it visible in your forum settings and try again, or paste the links of your topics here. The setting may no longer work once the forum is read-only, so do it soon.",
               "{name} 님이 쓴 글을 포럼이 보여 주지 않습니다. 프로필이 숨겨져 있거나 없는 닉네임입니다.\n내 프로필이라면 포럼 설정에서 공개로 바꾸고 다시 찾거나, 내가 쓴 글의 링크를 여기에 붙여 넣으세요. 포럼이 읽기 전용이 되면 설정을 바꾸지 못할 수 있으니 서두르세요."),
    "whole_forum": ("This is the address of a whole forum or of a search. Open a topic, a profile, a section or a tag in your browser, copy the address at the top and paste it here.",
                    "포럼 첫 화면이나 검색 결과의 주소입니다. 브라우저에서 글, 프로필, 게시판, 태그 가운데 하나를 열고 맨 위 주소를 복사해 여기에 붙여 넣으세요."),
    "not_understood": ("Type a username, or paste the address of a topic, a profile, a section or a tag.", "닉네임을 입력하거나 글, 프로필, 게시판, 태그의 주소를 붙여 넣으세요."),
    "nothing_there": ("The forum does not show this page. It may have been deleted, or only some people can see it.", "포럼이 이 페이지를 보여 주지 않습니다. 삭제됐거나 일부 사람에게만 보이는 페이지일 수 있습니다."),
    "left_out": ("Left out: {links} to something else. To save what was left out, paste it separately.", "{links}는 다른 곳의 주소라서 뺐습니다. 따로 붙여 넣으세요."),
    "no_answer": ("The {forum} forum does not answer right now. Check your internet connection, or try again later.", "{forum} 포럼이 지금 응답하지 않습니다. 인터넷 연결을 확인하거나 나중에 다시 해 보세요."),
    "trouble": ("The {forum} forum has a problem or is under maintenance right now. Try again later.", "{forum} 포럼에 지금 문제가 있거나 점검 중입니다. 나중에 다시 해 보세요."),
    "not_a_forum": ("Forum Keeper cannot read {forum}. It works with the War Thunder, Enlisted and Crossout forums and with others of the same kind (Discourse).",
                    "Forum Keeper는 {forum} 사이트를 읽을 수 없습니다. War Thunder, Enlisted, Crossout 포럼, 그리고 같은 종류(Discourse)의 다른 포럼에서 쓸 수 있습니다."),
    "needs_login": ("{forum} can be read only after logging in. Forum Keeper saves only what everyone can see.", "{forum}의 글은 로그인해야 볼 수 있습니다. Forum Keeper는 누구나 볼 수 있는 글만 저장합니다."),
    "blocked": ("{forum} is not letting this program in right now. Try again in a few hours.", "{forum}에서 지금 이 프로그램의 접속을 막고 있습니다. 몇 시간 뒤에 다시 해 보세요."),
    # The same, when it happens while saving something
    "nothing_there_saved": ("The forum does not show this any more. What you already saved is still here.", "포럼이 이제 이 페이지를 보여 주지 않습니다. 이미 저장한 것은 그대로 있습니다."),
    "no_answer_saved": ("The {forum} forum does not answer right now. What you already saved is still here. Check your internet connection, or try again later.",
                        "{forum} 포럼이 지금 응답하지 않습니다. 이미 저장한 것은 그대로 있습니다. 인터넷 연결을 확인하거나 나중에 다시 해 보세요."),
    "trouble_saved": ("The {forum} forum has a problem or is under maintenance right now. What you already saved is still here. Try again later.",
                      "{forum} 포럼에 지금 문제가 있거나 점검 중입니다. 이미 저장한 것은 그대로 있습니다. 나중에 다시 해 보세요."),
    "not_a_forum_saved": ("Forum Keeper cannot read {forum} any more: there is no forum of a kind it knows at this address now. What you already saved is still here.",
                          "Forum Keeper가 이제 {forum} 사이트를 읽을 수 없습니다. 이 주소에 읽을 수 있는 포럼이 없습니다. 이미 저장한 것은 그대로 있습니다."),
    "needs_login_saved": ("{forum} can now be read only after logging in. What you already saved is still here.", "{forum}의 글은 이제 로그인해야 볼 수 있습니다. 이미 저장한 것은 그대로 있습니다."),
    "blocked_saved": ("{forum} is not letting this program in right now. What you already saved is still here. Try again in a few hours.",
                      "{forum}에서 지금 이 프로그램의 접속을 막고 있습니다. 이미 저장한 것은 그대로 있습니다. 몇 시간 뒤에 다시 해 보세요."),
    # What is saved
    "saved": ("Saved on this PC", "저장한 글"),
    "listing": ("Making the list… {topics} so far", "목록을 만드는 중… 지금까지 {topics}"),
    "progress": ("{done} of {topics}", "{topics} 중 {done}개 확인"),
    "left": ("{time} left", "{time} 남음"),
    "finishing": ("Nearly done…", "마무리하는 중…"),
    "keep_open": ("You can use your PC meanwhile. Leave this window open or minimised.", "그동안 PC를 써도 됩니다. 이 창은 닫지 말고 그대로 두거나 최소화하세요."),
    "away": ("The forum does not answer right now. What is saved so far stays here. If the forum comes back, saving goes on by itself.", "포럼이 지금 응답하지 않습니다. 지금까지 저장한 것은 그대로 있습니다. 다시 열리면 저절로 이어서 저장합니다."),
    "asked_to_wait": ("The forum asked for a short break. Saving goes on by itself.", "포럼이 잠시 쉬어 달라고 했습니다. 곧 저절로 이어서 저장합니다."),
    "waiting": ("Waiting for its turn", "순서를 기다리는 중"),
    "paused": ("Paused. {done} of {topics} saved", "일시정지. {topics} 중 {done}개 저장"),
    "paused_update": ("Update paused. What was saved before is still here.", "업데이트를 일시정지했습니다. 전에 저장한 것은 그대로 있습니다."),
    "paused_early": ("Paused before anything was saved", "일시정지. 아직 저장한 것이 없습니다"),
    "deleted": ("{files} no longer at the original address", "{files}는 원래 주소에 없어 받지 못함"),
    "unreached": ("{files} not fully downloaded yet", "{files}는 아직 제대로 받지 못함"),
    "small": ("{pictures} only in a small version", "{pictures}은 작은 크기로만 저장함"),
    "unread": ("{topics} could not be read", "{topics}는 읽지 못함"),
    "missing": ("{posts} not shown by the forum, so not saved", "{posts}는 포럼이 보여 주지 않아 저장하지 못함"),
    "left_out_files": ("Files left out (too big, or of a risky kind): {n}", "파일 {n}개는 너무 크거나 위험할 수 있어 뺌"),
    "gone": ("{topics} no longer shown by the forum, so not saved", "{topics}는 포럼에서 더는 볼 수 없어 저장하지 못함"),
    "pause": ("Pause", "일시정지"), "go_on": ("Continue", "이어서 저장"), "again": ("Try again", "다시 시도"), "open": ("Open", "열기"), "more": ("More", "더 보기"),
    "update": ("Update", "업데이트"), "update_long": ("Update: look for new posts and missing pictures", "업데이트: 새 글과 빠진 사진 받기"),
    "open_folder": ("Open folder", "폴더 열기"), "recycle": ("Move to the Recycle Bin", "휴지통으로 보내기"),
    "ask_recycle": ("Move “{title}” to the Recycle Bin?\n\nIf the forum closes, you cannot save it again.", "‘{title}’ 저장본을 휴지통으로 보낼까요?\n\n포럼이 문을 닫으면 다시 저장할 수 없습니다."),
    "not_recycled": ("The folder could not be moved. Perhaps one of its files is open in another program.", "폴더를 옮기지 못했습니다. 다른 프로그램에서 그 안의 파일을 열어 두었을 수 있습니다."),
    # What stops the work
    "disk_full": ("The drive {drive} is full. Make room, then press “Try again”.", "{drive} 드라이브가 가득 찼습니다. 자리를 비운 뒤 ‘다시 시도’를 누르세요."),
    "cannot_write": ("Forum Keeper cannot write to the folder: {reason}", "저장 폴더에 파일을 쓸 수 없습니다: {reason}"),
    "crash": ("Something went wrong inside Forum Keeper. What was saved is still there.", "Forum Keeper에 문제가 생겼습니다. 이미 저장한 것은 그대로 있습니다."),
    "copy_details": ("Copy details", "오류 내용 복사"), "copied": ("Copied", "복사됨"),
    "cannot_start": ("Forum Keeper could not start.", "Forum Keeper를 시작하지 못했습니다."),
    # The window itself
    "change_folder": ("Change folder", "폴더 바꾸기"),
    "folder_missing": ("The folder {folder} is not there. Is its drive connected?", "{folder} 폴더가 없습니다. 드라이브가 연결돼 있는지 확인하세요."),
    "icon": ("Desktop icon for your saved posts", "저장한 글 아이콘을 바탕 화면에 만들기"), "shortcut": ("Saved forum posts", "저장한 포럼 글"),
    "ask_close": ("Stop saving and close?\n\nThe rest will be saved the next time you open Forum Keeper.", "저장을 멈추고 닫을까요?\n\n나머지는 다음에 Forum Keeper를 열면 이어서 저장합니다."),
    "closing": ("Closing…", "닫는 중…"),
    "still_closing": ("Forum Keeper is still closing. Open it again in a moment.", "Forum Keeper가 아직 닫히는 중입니다. 잠시 뒤에 다시 열어 주세요."),
}
MONTHS = "January February March April May June July August September October November December".split()


class Say:
    def __init__(self, language: str):
        self.korean = language == "ko"

    def __call__(self, key: str, **values) -> str:
        return TEXTS[key][self.korean].format(**values)

    def _count(self, n: int, one: str, many: str, korean: str) -> str:
        return korean.format(f"{n:,}") if self.korean else f"{n:,} {one if n == 1 else many}"

    def topics(self, n: int) -> str:
        return self._count(n, "topic", "topics", "글 {}개")

    def posts(self, n: int) -> str:
        return self._count(n, "post", "posts", "댓글까지 {}개")

    def replies(self, n: int) -> str:
        return self._count(n, "reply", "replies", "댓글 {}개")

    def missing(self, n: int) -> str:
        return self._count(n, "post", "posts", "댓글 {}개")

    def pictures(self, n: int) -> str:
        return self._count(n, "picture", "pictures", "사진 {}장")

    def files(self, n: int) -> str:
        """Where a zip or a video may be among them."""
        return self._count(n, "picture or file", "pictures or files", "사진이나 파일 {}개")

    def links(self, n: int) -> str:
        return self._count(n, "link", "links", "링크 {}개")

    def time(self, minutes: float) -> str:
        """Rounded up, because nobody minds when it is over earlier."""
        n = next((n for n in (1, 2, 3, 5, 10, 15, 20, 30, 45, 60) if minutes <= n), None)
        if n is None or n == 60:
            hours = max(1, int(minutes / 60 + 0.9))
            return f"약 {hours}시간" if self.korean else "about an hour" if hours == 1 else f"about {hours} hours"
        return f"약 {n}분" if self.korean else "about a minute" if n == 1 else f"about {n} minutes"

    def date(self, when: str) -> str:
        d = datetime.fromisoformat(when.replace("Z", "+00:00")).astimezone()
        return f"{d.year}년 {d.month}월 {d.day}일" if self.korean else f"{d.day} {MONTHS[d.month - 1]} {d.year}"

    def month(self, when: str) -> str:
        year, month = int(when[:4]), int(when[5:7])
        return f"{year}년 {month}월" if self.korean else f"{MONTHS[month - 1]} {year}"

    def problem(self, e: BaseException | Problem, forum: str, drive: str = "", saving: bool = False) -> str:
        """Why something did not work, and what to do about it. saving: it stopped a save, so say that nothing is lost."""
        if isinstance(e, ForumError):
            e = e.problem
        if isinstance(e, Problem):
            key = {Problem.NO_ANSWER: "no_answer", Problem.TROUBLE: "trouble", Problem.NOT_A_FORUM: "not_a_forum", Problem.NEEDS_LOGIN: "needs_login", Problem.BLOCKED: "blocked",
                   Problem.NOT_FOUND: "nothing_there", Problem.NO_SUCH_PERSON: "nothing_there"}[e]
            return self(key + "_saved" if saving else key, forum=forum)
        if isinstance(e, CannotWrite):
            cause = e.__cause__ or (e.args[0] if e.args else e)
            if getattr(cause, "errno", 0) == 28 or getattr(cause, "winerror", 0) in (39, 112) or "disk is full" in str(cause):
                return self("disk_full", drive=drive)
            return self("cannot_write", reason=getattr(cause, "strerror", None) or cause)
        return self("crash")
