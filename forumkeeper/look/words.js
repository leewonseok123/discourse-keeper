"use strict";
// The pages are written in English and speak the language of the browser that opens them, so a copy can be handed to anyone.
const plural = (n, ...forms) => forms[{ one: 0, few: 1, many: 2 }[new Intl.PluralRules("ru").select(n)] ?? 2];
const WORDS = {
  en: {
    overview: "Saved forum posts", all: "All topics", go: "Go to post", copy: "Copy text", copied: "Copied", discord: "In parts for Discord", author: "topic author", postGone: "no longer shown in this topic on the forum", saved: "Saved", original: "Original", archive: "Other copies",
    title: "Topic", by: "Started by", when: "Date", posts: "Posts", pictures: "Pictures", search: "Search titles and posts", sections: "All sections", everything: "Started or replied",
    started: "Started", replied: "Replies to others", onlyReplies: "Only the replies are saved here, not the whole topic.", none: "Nothing found.", inTopics: "In titles", inPosts: "In posts", more: "Show more",
    gone: "The forum did not show this topic when Forum Keeper tried to save it. It may have been deleted, or only some people can see it.", missing: "Missing", unfinished: "This copy is not complete yet.", notSaved: "not saved",
    repliesN: (n, s) => `${s} ${n === 1 ? "reply" : "replies"}`,
    topicsN: (n, s) => `${s} ${n === 1 ? "topic" : "topics"}`, postsN: (n, s) => `${s} ${n === 1 ? "post" : "posts"}`, picturesN: (n, s) => `${s} ${n === 1 ? "picture" : "pictures"}`,
    likesN: (n, s) => `${s} ${n === 1 ? "like" : "likes"}`, votersN: (n, s) => `${s} ${n === 1 ? "voter" : "voters"}`, replyN: (n, s) => `reply to ${s}`, searching: (n, s) => `Searching… ${s} %`,
    lostN: (n, s) => `${s} ${n === 1 ? "picture or file" : "pictures or files"} that could not be saved`, lostPostsN: (n, s) => `${s} ${n === 1 ? "post" : "posts"} that the forum did not show`,
    smallN: (n, s) => `${s} ${n === 1 ? "picture" : "pictures"} only in a small version`, unreadN: (n, s) => `${s} ${n === 1 ? "topic" : "topics"} could not be read`, goneN: (n, s) => `${s} ${n === 1 ? "topic" : "topics"} that the forum did not show`,
  },
  ko: {
    overview: "저장한 포럼 글", all: "전체 목록", go: "글 번호로 이동", copy: "원문 복사", copied: "복사됨", discord: "디스코드용 나눠 복사", author: "작성자", postGone: "포럼의 이 글에서 더는 보이지 않음", saved: "저장한 날", original: "원래 주소", archive: "다른 사본",
    title: "제목", by: "작성자", when: "날짜", posts: "글+댓글", pictures: "사진", search: "제목과 본문에서 찾기", sections: "모든 게시판", everything: "글과 댓글 모두",
    started: "직접 쓴 글", replied: "남의 글에 단 댓글", onlyReplies: "이 글 전체가 아니라 직접 단 댓글만 저장했습니다.", none: "찾는 내용이 없습니다.", inTopics: "제목", inPosts: "본문", more: "더 보기",
    gone: "저장할 때 포럼이 이 글을 보여 주지 않았습니다. 지워졌거나 일부 사람에게만 보이는 글일 수 있습니다.", missing: "빠진 것", unfinished: "아직 다 저장되지 않은 사본입니다.", notSaved: "저장 못 함",
    repliesN: (n, s) => `댓글 ${s}개`, topicsN: (n, s) => `글 ${s}개`, postsN: (n, s) => `댓글까지 모두 ${s}개`, picturesN: (n, s) => `사진 ${s}장`, likesN: (n, s) => `좋아요 ${s}`, votersN: (n, s) => `${s}명 투표`,
    replyN: (n, s) => `${s}번에 답글`, searching: (n, s) => `찾는 중… ${s} %`, lostN: (n, s) => `저장하지 못한 사진이나 파일 ${s}개`, lostPostsN: (n, s) => `포럼이 보여 주지 않은 댓글 ${s}개`,
    smallN: (n, s) => `작은 크기로만 저장한 사진 ${s}장`, unreadN: (n, s) => `읽지 못한 글 ${s}개`, goneN: (n, s) => `포럼이 보여 주지 않은 글 ${s}개`,
  },
  ru: {
    overview: "Сохранённые темы", all: "Все темы", go: "К сообщению №", copy: "Копировать текст", copied: "Скопировано", discord: "По частям для Discord", author: "автор темы", postGone: "форум больше не показывает в этой теме", saved: "Сохранено", original: "Оригинал", archive: "Другие копии",
    title: "Тема", by: "Автор", when: "Дата", posts: "Сообщения", pictures: "Картинки", search: "Поиск по темам и сообщениям", sections: "Все разделы", everything: "Свои темы и ответы",
    started: "Свои темы", replied: "Ответы в чужих темах", onlyReplies: "Здесь сохранены только ответы, а не вся тема.", none: "Ничего не найдено.", inTopics: "В названиях", inPosts: "В сообщениях", more: "Показать ещё",
    gone: "Когда тему сохраняли, форум её не показал. Возможно, её удалили или она видна не всем.", missing: "Не хватает", unfinished: "Копия ещё не полная.", notSaved: "не сохранена",
    repliesN: (n, s) => `${s} ${plural(n, "ответ", "ответа", "ответов")}`, topicsN: (n, s) => `${s} ${plural(n, "тема", "темы", "тем")}`, postsN: (n, s) => `${s} ${plural(n, "сообщение", "сообщения", "сообщений")}`,
    picturesN: (n, s) => `${s} ${plural(n, "картинка", "картинки", "картинок")}`, likesN: (n, s) => `Нравится: ${s}`, votersN: (n, s) => `Голосов: ${s}`, replyN: (n, s) => `ответ на № ${s}`,
    searching: (n, s) => `Поиск… ${s} %`, lostN: (n, s) => `не удалось сохранить картинок и файлов: ${s}`, lostPostsN: (n, s) => `форум не показал сообщений: ${s}`,
    smallN: (n, s) => `картинок только в уменьшенном виде: ${s}`, unreadN: (n, s) => `не удалось прочитать тем: ${s}`, goneN: (n, s) => `форум не показал тем: ${s}`,
  },
};
const LANGUAGE = (navigator.languages || [navigator.language]).map(l => l.slice(0, 2)).find(l => WORDS[l]) || "en";
const say = (key, n) => n === undefined ? WORDS[LANGUAGE][key] : WORDS[LANGUAGE][key](+n, new Intl.NumberFormat(LANGUAGE).format(n));
const each = (selector, work, inside = document) => inside.querySelectorAll(selector).forEach(work);
document.documentElement.lang = LANGUAGE;
document.documentElement.classList.add("scripted");
each("[data-t]", e => { e.textContent = say(e.dataset.t, e.dataset.n); });
{
  const day = new Intl.DateTimeFormat(LANGUAGE, { dateStyle: "medium" }), minute = new Intl.DateTimeFormat(LANGUAGE, { dateStyle: "medium", timeStyle: "short" });
  each("time", e => { const d = new Date(e.dateTime); if (!isNaN(d)) e.textContent = (e.classList.contains("day") ? day : minute).format(d); });
}
