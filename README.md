# Forum Keeper

Type your forum username or paste a link, and Forum Keeper saves the posts and pictures to your PC, so you can read them without internet. It is for the War Thunder, Enlisted and Crossout forums, and other Discourse forums.

[한국어 설명](README.ko.md)

**[Download ForumKeeper.zip](https://github.com/leewonseok123/discourse-keeper/releases/latest/download/ForumKeeper.zip)** (64-bit Windows, 13 MB; tried on Windows 11, not yet on Windows 10)<br>
On a phone? Open this page on your PC: https://github.com/leewonseok123/discourse-keeper

1. Extract the zip (right-click it, then Extract All).
2. Open the `Forum Keeper` folder and double-click `Forum Keeper (Python).exe`.
3. Type your username or paste a link and press **Find**. Your forum name can differ from your name in the game, so check that the titles shown are yours. If nothing is found, type the name with the same capital letters as on the forum. If you see a box for your replies in other people's topics, it is already ticked; untick it if you don't need them. Then press **Save**.

**The War Thunder, Enlisted and Crossout forums turn read-only on December 28, 2026, and are taken down after February 8, 2027** ([War Thunder](https://forum.warthunder.com/t/the-war-thunder-forum-closure/370315), [Enlisted](https://forum.enlisted.net/t/the-enlisted-forum-closure/187857), [Crossout](https://crossout.net/en/news/670)).

**Before December 28:** private messages, and suggestions still waiting for approval, are not saved. Get them with the forum's own export: log in, then Preferences, Account, Request Archive. It holds only what you wrote, as text. Messages you received and pictures are not in it, so copy those yourself. Logging in and the export may stop working once the forum is read-only.

**Also before December 28:** if your profile is hidden, make it visible in your forum settings, or paste the links of your topics, all of them at once if you like.

![The Forum Keeper window, with a box for a username or a link and the Find button](docs/window.png)

## What gets saved

![A saved topic open in a browser](docs/page.png)

You can save a topic, a section, a tag, or everything a person wrote. A username is looked up on the three forums above. For another Discourse forum, paste a link. With a username you get the topics that person started and their replies in other people's topics; untick the box to leave the replies out.

Everything goes into `Saved forum posts` in your user folder:

```
Saved forum posts\
  index.html                    everything you saved
  <name> (forum address)\
    index.html                  the list of topics, with a search
    topics\<title> <number>\    one topic: its page and its pictures
    data\                       what the program needs to continue later
```

- The pages open in your browser without internet, and without Forum Keeper.
- When you save several topics in one go (a person, a section, a tag, or several links pasted together), the list page searches titles and the words of every post.
- Each post has a **Copy text** button. Posts over 2,000 characters also get numbered buttons that copy them in Discord-sized parts.
- Attached files and videos uploaded to a post are saved too. YouTube and similar players stay as links.
- If something could not be saved, the program says so, in the window and at the bottom of the topic page. When another try may help, there is a **Try again** button.
- You can pause. If you close the program while it is saving, it goes on the next time you open it.
- Later, press **More**, then **Update**, to get new topics, new replies and missing pictures. It also asks again for pictures that were not at their address. Topics and replies that the forum no longer shows by then stay in your copy.

## `python312.dll was not found`

The program was started from inside the zip. Extract the zip first, then run the exe in the new folder. You do not need to install Python.

## Open it again, or remove it

To open Forum Keeper again, double-click the same exe. To remove it, delete its folder. Your saved posts stay in `Saved forum posts`. One small settings file stays in `%APPDATA%\Forum Keeper`.

The desktop icon that you can make with the button at the bottom of the window opens the page of your saved posts, not the program.

## Is it safe?

One person made this, with the help of AI (Claude).

The exe is the official Python program from python.org under another name. Our own code is in the `app` folder as text you can read, and it starts at `sitecustomize.py`. Python's own library is in `python312.zip`. `build.py` packs it in compiled form, so that part is not readable text. If Windows shows no warning, that is because it knows Python. It does not mean that anyone has checked this program.

It has no login, uploads nothing, collects no statistics and does not update itself. The forum and the servers that hold its pictures see your internet address, as they do when you use a browser.

If Windows or your antivirus blocks it, do not turn the protection off. Leave it blocked and [tell me](https://github.com/leewonseok123/discourse-keeper/issues). Meanwhile, use one of the other ways below.

So far it has been tried on one PC, running Windows 11 with ESET antivirus. It has not been tried with Microsoft Defender or Smart App Control yet.

## Going easy on the forum

It goes slowly on purpose, so a big section can take hours. It asks for one page of text per second, and at most about three pictures or files per second from one server. It follows the forum's robots.txt, waits when the server asks it to, and gives its name as `ForumKeeper`.

Forum owners can keep every copy of the program out with this in robots.txt:

```
User-agent: ForumKeeper
Disallow: /
```

## The posts belong to their writers

This copy is for you to read. Ask the writers before you give it to other people or put it online. Forum Keeper is not connected to Gaijin, Discourse or the Python Software Foundation.

## Other ways

- A few posts: print the page to PDF from your browser.
- Everything you wrote, as text: the forum's Request Archive (log in, then Preferences, Account). Messages you received and pictures are not in it. It may stop working once the forum is read-only.
- A whole forum as data: [Chronicon](https://github.com/19-84/chronicon).

## What it cannot do

- Read private posts, or forums that need a login.
- Bring back pictures that are already gone from the internet.
- Save a whole forum in one go.
- Save files over 300 MB, or SVG pictures (they can carry a program).
- Save profile pictures.

## Mac, Linux and developers

Download [the source](https://github.com/leewonseok123/discourse-keeper/archive/refs/heads/main.zip), extract it, and run this in that folder:

```
python3 -m forumkeeper
```

You need Python 3.12 or newer with Tk. It has not been tested on Mac or Linux.

Run the tests with `python -X utf8 -m unittest discover -s tests`. To make the Windows zip, use Python from python.org on Windows: `python -m pip install certifi`, then `python build.py`.

Found a bug? [Open an issue](https://github.com/leewonseok123/discourse-keeper/issues). If the window offered **Copy details**, paste that text in. The page is public, so read it first.

## License

[MIT](LICENSE)
