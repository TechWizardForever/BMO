# BMO

BMO from Adventure Time, living on your computer. You say "Hey BMO" and he talks back. Everything runs on your
own machine: no cloud, no account, and nothing you say ever leaves the PC, except a town name when you ask for its
weather, or the kind of radio station you ask for. In the drawing chat, what you draw and the name you give go to the
other BMOs in your room.

This is a fan project. It's free and non-commercial, and it has nothing to do with Cartoon Network or anyone
behind Adventure Time. BMO's name and look belong to them.

## What he does

Mostly he talks. His main brain is a 30B model that runs on his own engine (ik_llama.cpp, built on your PC, with
[Ollama](https://ollama.com) fetching the brains), and when something needs more than chat he can switch to a coding
brain, an engineering brain, or a vision brain that can look at pictures and your screen. He asks before he switches.

He can also:

- open programs, click and type in them, change the volume and the text size. Anything that changes something
  gets asked first, and he won't type into password boxes
- make simple 3D-printable parts if you describe them, like "make a 20 millimeter cube with an 8 millimeter hole
  through the middle". More in [docs/3D_PARTS.md](docs/3D_PARTS.md)
- play GameCube games through Dolphin, with a controller or the keyboard. No games come with him. You bring your
  own, and he can import them off a USB stick
- play your movies and shows from the Videos folder and handle them by voice: "play Adventure Time season 2
  episode 3", "pause", "skip ahead 30 seconds", "next episode", "stop". A movie picks up where you stopped it,
  and a show carries on from the last episode you watched. Like the games, no videos come with him
- play your music from the Music folder ("shuffle my music", "next song", "turn down the music", "stop the music").
  "Show my music" puts your songs in a carousel, A to Z by artist, and music notes bounce around the screen while
  one plays. No music comes with him either
- play internet radio ("play jazz radio", "put on NPR", "next station", "save this station"), with a little pixel
  radio on his screen and music notes popping out of it
- show your movies on his screen ("show my movies"), so you can scroll through them and say "play number 3", or
  your games in the game library ("show my games"), a full-screen menu you pick from with a controller
- sort the games, movies and music in your Downloads folder or on a USB stick into the right places ("sort my
  downloads", "sort my USB"), after you say yes, and eject the stick when you're done ("eject the USB")
- find the fastest settings for your computer ("run the speed test")
- set timers and reminders, which still go off when he's asleep
- remember things you tell him ("remember that my sister's birthday is May 3rd"), and your name ("my name is Sam")
- tell you the weather for any day in the next two weeks ("what's the weather on November 8th?"), show the rain
  radar, and warn you about severe weather if you turn that on (radar and warnings are for the United States)
- tell you what's in the sky: the moon, the planets, space station passes, eclipses and meteor showers
- show you every command on his screen ("what can you do?")
- keep projects, back himself up to a USB stick, and a bunch more. Everything he understands
  is in [VOICE_COMMANDS.md](VOICE_COMMANDS.md), a list you can print and keep next to him

While he swaps brains you can play BMO Jump, a little running game where you jump boulders and duck birds. It
remembers the level you got to.

When you minimize his face or switch to another app in front of it, a little BMO comes out on your desktop, and goes
away when the face is back. Drag him anywhere you like; his mouth moves when BMO talks, and a double-click brings the
face back. Say "hide the desktop pet" to put him away, or "show the desktop pet" to bring him out.

A pixel-art editor for his face and his desktop pet: draw your own characters, or start from a copy of BMO. Open it
from your app menu (BMO Frame Editor), by saying "open the frame editor", or with `.venv/bin/python frame_editor.py`.

A drawing chat for BMOs at home: everyone in a room draws on one canvas and sees each other's lines as they're drawn.
Open it from your app menu (BMO Drawing Chat), give your name, then join a room from the list or open your own. A room
is named after whoever has been in it longest, and it's deleted when everyone has left. Friends farther away can join
through a small relay you put on Cloudflare ([chat_relay/README.md](chat_relay/README.md)).

He was built with an old CRT in mind, so he has a moving face, a bit of static now and then, and the old Windows
screensavers when nobody's using him. He also updates himself from this repo, but only from releases I've signed.

## What you need

- 64-bit Linux. How sure I am about each one:

  | Linux | How sure |
  |---|---|
  | Linux Mint 22.3 Xfce | Works. It's what BMO runs on every day. |
  | Linux Mint 27 Xfce, Ubuntu 26.04, Debian 12 and 13, Fedora 44, Arch, openSUSE Tumbleweed | Should work. In a test copy of each one his installer's steps worked and his self-test passed, but nobody has used him on them yet. |
  | Linux Mint 22.3 Cinnamon or MATE, Ubuntu 24.04 and its flavors | A guess. They're close relatives of the ones above. |
  | Anything else | A guess. On Wayland desktops (the default on Ubuntu, KDE and Fedora) he can't switch windows, click for you or dim the screen. |

- 32 GB of RAM and a CPU with AVX2 (8 threads or more is better). Everything runs on the CPU, so no graphics
  card needed.
- Around 100 GB of free space. The brains alone are about 78 GB.
- Or BMO Lite (`./install.sh --lite`): one smaller brain and no project mode, for a PC with 16 GB of RAM (7 GB free
  while he runs) and around 20 GB of free space.
- A mic, speakers, and internet for the install.

## Installing

```bash
git clone https://github.com/TechWizardForever/BMO.git
cd BMO
./install.sh --check
./install.sh
```

`--check` only looks at your computer and tells you what's missing. It doesn't change anything. The real install
asks for your password for the system packages, then downloads the brains, Dolphin and the screensavers. It takes
a while. If it gets interrupted, just run it again and it carries on.

On Fedora and openSUSE it also adds RPM Fusion's or Packman's full ffmpeg, because their own can't play H.265 (HEVC)
movies and shows. To leave it out, run `BEMO_SKIP_MOVIE_CODECS=1 ./install.sh`.

His voice is a fan-made Piper voice (63.5 MB). It comes from the
[voice-1 release](https://github.com/TechWizardForever/BMO/releases/tag/voice-1) and gets checked before it's
installed.

A ready-made USB installer is on the way.

### On Windows

BMO Lite also runs on Windows 10 and 11 (64-bit), on the CPU, for a PC with 16 GB of RAM and about 12 GB of free
space. Download [install-windows.cmd](https://github.com/TechWizardForever/BMO/raw/main/install-windows.cmd) and
double-click it. If Windows says it protected your PC, click "More info", then "Run anyway". If it asks "Do you want
to run this file?", click "Run". It installs BMO for you only, in your AppData folder, with no administrator
password, puts him and his apps in the Start menu, and starts him when you sign in. If it gets interrupted, run it
again and it carries on. To uninstall him, use Settings > Apps.

How sure I am: fairly sure, for typing to him. He was installed and tried on one real Windows 10 PC; talking to him
there, and Windows 11, haven't been tried yet. On Windows he doesn't click or type for you, and he doesn't change the
screen's resolution.

## Things to try first

Say "Hey BMO" to start him. The very first start takes about a minute while his brain loads. Then get him set up
for your room and your screen:

- "Hey BMO, learn my voice". You say "Hey BMO" a few times and talk for ten seconds, so he wakes up for you and
  not for the TV.
- "Hey BMO, calibrate the screen". A test pattern comes up and you just talk to it: "smaller", "bigger", "move
  left", "the left side is cut off", "lower resolution", and "keep it" when it fits. Handy on a CRT or a TV
  that cuts off the edges.
- "Hey BMO, list screen resolutions", then "Hey BMO, test screen resolution 1280 by 720". He goes back on his
  own unless you say "Hey BMO, approve display changes".
- "Hey BMO, make the text bigger" or "Hey BMO, make the mouse pointer bigger" if things are hard to read from
  the couch.

Then some of the fun stuff:

- "Hey BMO, what can you do on this computer?"
- "Hey BMO, play Adventure Time season 1 episode 1" (once you've put some episodes in your Videos folder)
- "Hey BMO, set a timer for 10 minutes"
- "Hey BMO, make a 20 millimeter cube with an 8 millimeter hole through the middle"
- "Hey BMO, check for updates"
- "Hey BMO, go to sleep" puts him in standby, and "Hey BMO" wakes him back up

## For developers

`bash tests/run_all.sh` runs the tests. You don't need a mic or any of the models for them. Python package
versions are pinned in `installer/requirements.lock`, which `tools/make_lock.py` makes.

## License

BMO's code is GPL-3.0 (see [LICENSE](LICENSE)). Everything he's built on is listed with its license in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). The "Hey BMO" wake-word detector is CC BY-NC-SA 4.0, so that
part is non-commercial only.
