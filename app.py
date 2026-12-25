import os
import time
from systems.quiet_failures import noted

# SDL keeps the PC "awake" by resetting X's idle timer when the window opens and every 30 s after, so with
# BMO awake the 4-minute screensaver could never start (seen on the CRT, 2026-10-22). BMO runs his own saver.
os.environ.setdefault("SDL_VIDEO_ALLOW_SCREENSAVER", "1")
# On Windows his face asks for real pixels (2026-12-23): one sized for a screen at 150% would be scaled up, blurry and
# bigger than the screen (systems/adapters/windows_display.py reads the screen in real pixels).
os.environ.setdefault("SDL_WINDOWS_DPI_AWARENESS", "permonitorv2")

import pygame
from pygame import K_ESCAPE, K_F11

import config
from systems.chat import Chat, State
from systems.display import DisplayManager
from systems.pointer import PointerHider
from systems.render import FaceRenderer
from systems.typing_box import TypingBox


HELP_KEYS = {pygame.K_UP: "up", pygame.K_DOWN: "down", pygame.K_LEFT: "left", pygame.K_RIGHT: "right",
             pygame.K_RETURN: "enter", pygame.K_KP_ENTER: "enter", pygame.K_PAGEUP: "pageup", pygame.K_PAGEDOWN: "pagedown"}
DOUBLE_CLICK_SECONDS = 0.45  # two clicks on a project this close together rename it

# The install screen's keys (systems/first_boot.py). Space works as Enter for a one-handed setup.
SETUP_KEYS = {pygame.K_RETURN: "enter", pygame.K_KP_ENTER: "enter", pygame.K_SPACE: "enter", pygame.K_s: "skip",
              pygame.K_y: "yes", pygame.K_n: "no", pygame.K_UP: "up", pygame.K_DOWN: "down",
              **{getattr(pygame, f"K_{n}"): str(n) for n in range(1, 10)}}


def _clipboard_text():
    """The clipboard's text for pasting into the typing box ("" when there's none)."""
    try:
        if not pygame.scrap.get_init():
            pygame.scrap.init()
        # The text editor offers only "text/plain;charset=utf-8", and asking for plain "text/plain" got nothing
        # (voice test 2026-12-13: Ctrl+V did nothing).
        kinds = [pygame.SCRAP_TEXT, "text/plain;charset=utf-8", "UTF8_STRING", "STRING", "TEXT"]
        try:
            kinds.extend(kind for kind in pygame.scrap.get_types()
                         if isinstance(kind, str) and kind.startswith("text/") and kind not in kinds)
        except pygame.error:
            pass
    except pygame.error:
        return ""
    raw = None
    for kind in kinds:
        try:
            raw = pygame.scrap.get(kind)
        except pygame.error:
            continue
        if raw:
            break
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    return str(raw or "").replace("\x00", "")


class App:
    def __init__(self, screen_width, screen_height):
        self._pointer = None
        self._running = True
        self.reference_width = int(screen_width)
        self.reference_height = int(screen_height)
        self.SCREEN_WIDTH = int(screen_width)
        self.SCREEN_HEIGHT = int(screen_height)
        self.fullscreen = False
        self._display = None
        self._screen = None
        self.viewport_rect = pygame.Rect(0, 0, self.SCREEN_WIDTH, self.SCREEN_HEIGHT)
        self.face_renderer = None
        self.chat = None
        self.typing_box = None  # typing to BMO (systems/typing_box.py)
        self._key_repeat_on = False
        self._gamepads = {}  # opened so the runner game and the install screen can read them
        self._display_generation = -1
        self._screen_checked_at = 0.0
        self.display_manager = DisplayManager(
            config.DISPLAY_SETTINGS_PATH,
            fallback_width=self.reference_width,
            fallback_height=self.reference_height,
            preview_timeout_seconds=config.DISPLAY_PREVIEW_TIMEOUT_SECONDS,
        )

    def _display_flags(self):
        return pygame.FULLSCREEN if self.fullscreen else pygame.NOFRAME

    @staticmethod
    def _to_the_front_on_windows(info=None):
        """His face in front when it opens on Windows: started by his Supervisor after "Hey BMO", or from the Start
        menu, it came up behind the window in use (the Windows test, 2026-12-24)."""
        if os.name != "nt":
            return False
        from systems.adapters import windows_desktop
        try:
            return windows_desktop.to_the_front(int((info or pygame.display.get_wm_info)()["window"]))
        except (OSError, KeyError, TypeError, ValueError, pygame.error):
            noted("app._to_the_front_on_windows")
            return False

    SCREEN_CHECK_SECONDS = 2.0

    def _check_the_screen_on_windows(self, now=None, window_size=None):
        """Windows' scale or resolution changing while he runs (the Windows test, 2026-12-24): Windows sized his window
        for the new scale, 1536 x 864 in the corner after 125%, until he restarted. The screen is read again, and his
        face made for it in real pixels. On Linux the Supervisor's screen watcher does this."""
        now = time.monotonic() if now is None else now
        if os.name != "nt" or self._display is None or now - self._screen_checked_at < self.SCREEN_CHECK_SECONDS:
            return False
        self._screen_checked_at = now
        state = self.display_manager.current_state()
        wanted = (int(state.width), int(state.height))
        live = self.display_manager.live_mode()
        if live and live != wanted:
            self.display_manager.apply_startup()   # a new resolution: his face is made again at the next look
            return True
        if not self.fullscreen and tuple((window_size or pygame.display.get_window_size)()) != wanted:
            self._apply_display_state(force=True)
            return True
        return False

    def _apply_display_state(self, *, force=False):
        generation = self.display_manager.generation
        if not force and generation == self._display_generation:
            return False

        state = self.display_manager.current_state()
        # Keep Bemo borderless and anchored at the upper-left of the selected X11
        # output. A window matching the monitor mode behaves like the appliance
        # surface without asking SDL to perform another mode switch; F11 still
        # provides SDL's true fullscreen mode when desired.
        os.environ.setdefault("SDL_VIDEO_WINDOW_POS", "0,0")
        self._display = pygame.display.set_mode(
            (int(state.width), int(state.height)), self._display_flags()
        )
        pygame.display.set_caption("Bemo / WIB")
        self._display.fill((0, 0, 0))

        if getattr(state, "fit", "app") == "desktop":
            # The whole desktop is already scaled into the safe area by an xrandr
            # transform; BMO fills his window like any other app.
            rect = pygame.Rect(0, 0, int(state.width), int(state.height))
        else:
            rect = pygame.Rect(
                int(state.crop_left),
                int(state.crop_top),
                int(state.viewport_width),
                int(state.viewport_height),
            )
        # DisplayManager already validates this; clamp once more before creating
        # a Pygame subsurface so a malformed hand-edited settings file cannot
        # bring down the renderer.
        rect.clamp_ip(self._display.get_rect())
        rect.width = max(1, min(rect.width, self._display.get_width() - rect.left))
        rect.height = max(1, min(rect.height, self._display.get_height() - rect.top))
        self.viewport_rect = rect
        self._screen = self._display.subsurface(rect)
        self.SCREEN_WIDTH = rect.width
        self.SCREEN_HEIGHT = rect.height
        self._display_generation = generation

        if self.face_renderer is not None:
            self.face_renderer.on_viewport_changed()
        return True

    def prepare_frame(self):
        if self._display is not None:
            # Crop margins are intentionally black. On an overscan-prone CRT or
            # converter they disappear offscreen while Bemo stays in the safe area.
            self._display.fill((0, 0, 0))

    def present(self):
        pygame.display.flip()

    def on_init(self):
        # Approved settings are reapplied on startup when the current monitor
        # supports them. A different monitor safely falls back to its live mode.
        self.display_manager.apply_startup()
        try:
            from systems.brightness import Brightness
            Brightness(config.SCREEN_BRIGHTNESS_PATH).restore()  # a dimmed screen stays dimmed (2026-12-22)
        except Exception:
            noted("app.on_init")
            pass
        pygame.init()
        self._apply_display_state(force=True)
        self._to_the_front_on_windows()
        self.face_renderer = FaceRenderer(self)
        self.chat = Chat(display_manager=self.display_manager)
        self.typing_box = TypingBox(self.chat.submit_typed, hide_after=config.TYPING_BOX_HIDE_SECONDS,
                                    paste=_clipboard_text)
        self.typing_box.suggester = self.chat.typing_suggestion  # completions (2026-12-12)
        self._running = True
        return True

    def _type(self, event):
        """A key for the typing box; True when the box took it, so it isn't also Esc's or Backspace's old job."""
        box = self.typing_box
        if box is None or self.chat is None:
            return False
        if self.chat.typing_locked() and event.key not in (K_ESCAPE, K_F11):
            return True  # BMO is tidying up a full chat: nothing typed until he's done (2026-12-09)
        busy = self.chat.state in (State.THINKING, State.RESPONDING, State.TALKING)
        game_keys = self.face_renderer.game_keys() if self.face_renderer else ()
        taken = box.key(event.key, getattr(event, "mod", 0), getattr(event, "unicode", ""), busy=busy,
                        game_keys=game_keys)
        self._match_key_repeat()
        return taken

    def _click(self, pos):
        """A left click on what the screen drew there (the projects sidebar, 2026-12-08); True when it was something."""
        if self.face_renderer is None or self.chat is None:
            return False
        viewport = getattr(self, "viewport_rect", None)
        if viewport is not None:
            pos = (pos[0] - viewport.left, pos[1] - viewport.top)
        action = self.face_renderer.click_target(pos)
        menu_was_open = getattr(self.face_renderer, "brain_menu_open", False)
        self.face_renderer.brain_menu_open = False  # any click closes the brain menu (2026-12-09)
        if action is None:
            return menu_was_open
        if action[0] == "brain_menu":
            self.face_renderer.brain_menu_open = not menu_was_open
        elif action[0] == "brain":
            self.chat.submit_brain(action[1])
        elif action[0] == "brains":
            self.chat.set_project_brains(action[1])
        elif action[0] == "voice":
            self.chat.set_project_voice(action[1])
        elif action[0] == "unattach":
            self.chat.unattach(action[1])
        elif action[0] == "project_action":
            self.chat.submit_project_action(action[1], action[2])
        elif action[0] == "notes":
            self.chat.show_notes()
        elif action[0] == "help":
            self.chat.help_pick(action[1])  # a subject on the help center, or back to the subjects (2026-12-17)
        elif action[0] == "side_bar":
            from systems import project_screen
            self._dragging_side = True  # the project list follows the mouse until it's let go (2026-12-12)
            project_screen.drag_side(self.face_renderer, pos[1])
        elif action[0] == "sidebar":
            from systems import project_screen
            project_screen.set_folded(action[1])  # the project list folded away, or back (2026-12-12)
        elif action[0] == "talk_bar":
            from systems import project_screen
            self._dragging_talk = True  # held down: the chat follows the mouse until it's let go
            project_screen.drag_talk(self.face_renderer, pos[1])
        elif action[0] == "open":
            # Twice quickly on the same project renames it (the owner's call 2026-12-12).
            now, last = time.monotonic(), getattr(self, "_last_open_click", (None, 0.0))
            if last[0] == action[1] and now - last[1] <= DOUBLE_CLICK_SECONDS:
                self._last_open_click = (None, 0.0)
                self.chat.submit_project_action("rename", action[1])
            else:
                self._last_open_click = (action[1], now)
                self.chat.submit_click(action[1])
        elif self.typing_box is not None:
            if action[0] == "new":
                self.typing_box.start_with("create project ")
            else:
                self.typing_box.show()
            self._match_key_repeat()
        return True

    def _project_chat_scroll(self, event):
        """The project chat scrolled with the wheel, Page Up / Down, or its bar dragged (2026-12-09). True when taken."""
        view = getattr(self.chat, "library_view", None)
        if self.face_renderer is None or view is None or not view.active or view.kind != "projects":
            self._dragging_talk = False
            return False
        from systems import project_screen
        viewport = getattr(self, "viewport_rect", None)
        top_left = (viewport.left, viewport.top) if viewport is not None else (0, 0)
        if event.type == pygame.MOUSEWHEEL:
            x, y = pygame.mouse.get_pos()
            size = (getattr(self, "SCREEN_WIDTH", 0), getattr(self, "SCREEN_HEIGHT", 0))  # what BMO draws on
            if all(size) and project_screen.over_side(*size, (x - top_left[0], y - top_left[1])):
                return project_screen.scroll_side(self.face_renderer, notches=event.y)  # the project list (2026-12-12)
            return project_screen.scroll_talk(self.face_renderer, notches=event.y)
        if event.type == pygame.KEYDOWN and event.key in (pygame.K_PAGEUP, pygame.K_PAGEDOWN):
            return project_screen.scroll_talk(self.face_renderer, pages=1 if event.key == pygame.K_PAGEUP else -1)
        if event.type == pygame.MOUSEMOTION and getattr(self, "_dragging_talk", False):
            y = event.pos[1] - (self.viewport_rect.top if getattr(self, "viewport_rect", None) is not None else 0)
            return project_screen.drag_talk(self.face_renderer, y)
        if event.type == pygame.MOUSEMOTION and getattr(self, "_dragging_side", False):
            return project_screen.drag_side(self.face_renderer, event.pos[1] - top_left[1])
        if event.type == pygame.MOUSEBUTTONUP and (getattr(self, "_dragging_talk", False)
                                                   or getattr(self, "_dragging_side", False)):
            self._dragging_talk = self._dragging_side = False
            return True
        return False

    def _match_key_repeat(self):
        """Held keys repeat while the box is open (holding Backspace deletes), and not otherwise: the brain-swap game
        would jump again and again."""
        want = bool(self.typing_box is not None and self.typing_box.visible)
        if want != self._key_repeat_on:
            pygame.key.set_repeat(*((400, 35) if want else ()))
            self._key_repeat_on = want

    def on_render(self):
        self.face_renderer.render()

    def on_event(self, event):
        if event.type in (pygame.WINDOWMINIMIZED, pygame.WINDOWRESTORED) and self.chat is not None:
            # While his face is out of sight the desktop pet stands in for it, and goes when it's back (the owner,
            # 2026-12-23): minimized, or left for another window on its screen
            self.chat.face_minimized(event.type == pygame.WINDOWMINIMIZED)
        elif event.type in (pygame.WINDOWFOCUSLOST, pygame.WINDOWFOCUSGAINED) and self.chat is not None:
            self.chat.face_focus(event.type == pygame.WINDOWFOCUSGAINED)
        update = getattr(self.chat, "update_view", None)
        if update is not None and update.active:
            return
        if event.type == pygame.MOUSEMOTION and self._pointer is not None:
            self._pointer.moved()
        if event.type == pygame.MOUSEMOTION and self.face_renderer is not None:
            viewport = getattr(self, "viewport_rect", None)
            left, top = (viewport.left, viewport.top) if viewport is not None else (0, 0)
            self.face_renderer.pointer = (event.pos[0] - left, event.pos[1] - top)  # a project's Delete shows under it
        elif event.type == pygame.WINDOWLEAVE and self.face_renderer is not None:
            self.face_renderer.pointer = None
        if self.chat and event.type in (
            pygame.KEYDOWN,
            pygame.KEYUP,
            pygame.MOUSEMOTION,
            pygame.MOUSEBUTTONDOWN,
            pygame.MOUSEBUTTONUP,
            pygame.MOUSEWHEEL,
        ):
            self.chat.note_user_activity()

        if event.type == pygame.JOYDEVICEADDED:
            try:
                pad = pygame.joystick.Joystick(event.device_index)
                self._gamepads[pad.get_instance_id()] = pad
            except pygame.error:
                pass
        elif event.type == pygame.JOYDEVICEREMOVED:
            self._gamepads.pop(event.instance_id, None)

        setup = getattr(self.chat, "setup_view", None)
        if setup is not None and setup.active:
            if event.type == pygame.KEYDOWN and event.key in SETUP_KEYS:
                setup.press(SETUP_KEYS[event.key])
            elif event.type == pygame.JOYBUTTONDOWN and event.button == 0:
                setup.press("enter")
            elif event.type == pygame.JOYHATMOTION and event.value[1]:
                setup.press("up" if event.value[1] > 0 else "down")

        setting_up = setup is not None and setup.active
        if self._project_chat_scroll(event):
            return
        # The help center: the arrows, Enter, Page Up / Down and the wheel move around it (2026-12-17).
        helping = getattr(self.chat, "help_key", None) if not setting_up else None
        if helping and event.type == pygame.MOUSEWHEEL and helping("up" if event.y > 0 else "down"):
            return
        if (helping and event.type == pygame.KEYDOWN and event.key in HELP_KEYS
                and not (self.typing_box is not None and self.typing_box.visible) and helping(HELP_KEYS[event.key])):
            return
        if event.type == pygame.DROPFILE and self.chat and not setting_up:
            # A file dropped on his window (2026-12-09): into the open project in project mode, with the typing box
            # open for what to do with it.
            if self.chat.submit_drop(event.file) and self.typing_box is not None:
                self.typing_box.show()
                self._match_key_repeat()
        typed = event.type == pygame.KEYDOWN and not setting_up and self._type(event)
        typed = typed or (event.type == pygame.MOUSEBUTTONDOWN and getattr(event, "button", 1) == 1
                          and not setting_up and self._click(event.pos))

        view = getattr(self.chat, "library_view", None)
        if view is not None and view.active and not setting_up:
            if getattr(self, "_pad_navigator", None) is None:
                from systems.pad_input import PadNavigator
                self._pad_navigator = PadNavigator()
            moved = self._pad_navigator.action(event)
            if moved:
                self.chat.library_pad(moved)

        if event.type == pygame.QUIT:
            # A window close, or a stop signal SDL turned into one (logged: live 2026-10-20 BMO quit on his own).
            print("BMO window: quit requested (window closed or stop signal)", flush=True)
            self._running = False
        elif event.type == pygame.KEYDOWN and not typed:
            if event.key == K_F11:
                self.fullscreen = not self.fullscreen
                self._apply_display_state(force=True)
            elif event.key == K_ESCAPE and getattr(self.face_renderer, "brain_menu_open", False):
                self.face_renderer.brain_menu_open = False
            elif event.key == K_ESCAPE and self.chat and self.chat.leave_project_mode():
                pass  # live 2026-12-09: Esc pressed to leave the projects screen closed BMO
            elif event.key == K_ESCAPE and self.chat and getattr(self.chat, "escape_screen", lambda: False)():
                pass  # and any other screen: it closes, BMO stays (hunt 2026-12-16)
            elif event.key == K_ESCAPE:
                print("BMO window: Esc pressed", flush=True)
                self._running = False
            elif event.key == pygame.K_BACKSPACE and self.chat:
                # Stop the current reply only; Bemo keeps running and listening.
                self.chat.cancel_generation()

        if self.face_renderer and not typed:
            self.face_renderer.handle_event(event)

    def on_cleanup(self):
        if self.chat:
            self.chat.stop()
        pygame.quit()

    def on_execute(self):
        if not self.on_init():
            return

        self.chat.init()
        self._pointer = PointerHider(pygame.mouse.set_visible)
        try:
            while self._running:
                if getattr(self.chat, "_update_restart_requested", False):
                    break
                if self.chat.worker_failed:
                    raise RuntimeError("BMO stopped listening; leaving so the Supervisor starts him again")
                # Timeout rollback is owned by the UI loop, so it still happens
                # even if the LLM is busy or unavailable.
                self.display_manager.tick()
                self._check_the_screen_on_windows()
                self._apply_display_state()
                for event in pygame.event.get():
                    self.on_event(event)
                if self.typing_box is not None:
                    if self.typing_box.visible and self.chat.typing_locked():
                        self.typing_box.hide()  # what's typed so far stays for after
                    self.typing_box.tick()
                    self._match_key_repeat()
                self._pointer.tick()
                self.on_render()
        finally:
            self.on_cleanup()
