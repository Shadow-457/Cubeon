"""StatusNotifierItem and its menu for Linux desktops with a tray host."""
import asyncio

from dbus_next import Variant
from dbus_next.aio import MessageBus
from dbus_next.constants import PropertyAccess
from dbus_next.service import ServiceInterface, dbus_property, method
from PIL import Image

_WATCHER = "org.kde.StatusNotifierWatcher"
_ITEM = "/StatusNotifierItem"
_MENU = "/MenuBar"


class _Item(ServiceInterface):
    def __init__(self, icon_path, on_open):
        super().__init__("org.kde.StatusNotifierItem")
        with Image.open(icon_path) as image:
            rgba = image.convert("RGBA")
        red, green, blue, alpha = rgba.split()
        pixmap = Image.merge("RGBA", (alpha, red, green, blue))
        self.pixmaps = [[rgba.width, rgba.height, pixmap.tobytes()]]
        self.on_open = on_open

    @dbus_property(access=PropertyAccess.READ)
    def Category(self) -> "s":
        return "ApplicationStatus"

    @dbus_property(access=PropertyAccess.READ)
    def Id(self) -> "s":
        return "cubeon"

    @dbus_property(access=PropertyAccess.READ)
    def Title(self) -> "s":
        return "Cubeon"

    @dbus_property(access=PropertyAccess.READ)
    def Status(self) -> "s":
        return "Active"

    @dbus_property(access=PropertyAccess.READ)
    def IconName(self) -> "s":
        return ""

    @dbus_property(access=PropertyAccess.READ)
    def IconPixmap(self) -> "a(iiay)":
        return self.pixmaps

    @dbus_property(access=PropertyAccess.READ)
    def ToolTip(self) -> "(sa(iiay)ss)":
        return ["", self.pixmaps, "Cubeon", ""]

    @dbus_property(access=PropertyAccess.READ)
    def ItemIsMenu(self) -> "b":
        return False

    @dbus_property(access=PropertyAccess.READ)
    def Menu(self) -> "o":
        return _MENU

    @method()
    def Activate(self, x: "i", y: "i"):
        self.on_open()


class _Menu(ServiceInterface):
    def __init__(self, on_open, on_quit):
        super().__init__("com.canonical.dbusmenu")
        self.actions = {1: on_open, 2: on_quit}
        self.items = {
            0: {"children-display": Variant("s", "submenu")},
            1: {"label": Variant("s", "Open Cubeon")},
            2: {"label": Variant("s", "Quit Cubeon")},
        }

    @dbus_property(access=PropertyAccess.READ)
    def Version(self) -> "u":
        return 4

    @dbus_property(access=PropertyAccess.READ)
    def TextDirection(self) -> "s":
        return "ltr"

    def _properties(self, item_id, names):
        return {key: value for key, value in self.items.get(item_id, {}).items()
                if not names or key in names}

    @method()
    def GetLayout(self, parent: "i", depth: "i", names: "as") -> "u(ia{sv}av)":
        children = [Variant("(ia{sv}av)", [item, self._properties(item, names), []])
                    for item in self.actions] if parent == 0 and depth != 0 else []
        return [1, [parent, self._properties(parent, names), children]]

    @method()
    def GetGroupProperties(self, items: "ai", names: "as") -> "a(ia{sv})":
        return [[item, self._properties(item, names)] for item in (items or self.items)
                if item in self.items]

    @method()
    def AboutToShow(self, item: "i") -> "b":
        return False

    @method()
    def Event(self, item: "i", event: "s", data: "v", timestamp: "u"):
        if event == "clicked" and item in self.actions:
            self.actions[item]()

    @method()
    def EventGroup(self, events: "a(isvu)") -> "ai":
        for event in events:
            self.Event(*event)
        return [event[0] for event in events if event[0] not in self.items]


class LinuxTray:
    def __init__(self, icon_path, *, on_open, on_quit, on_lost):
        self.item = _Item(icon_path, on_open)
        self.menu = _Menu(on_open, on_quit)
        self.on_lost = on_lost
        self.bus = None
        self._monitor = None

    async def start(self):
        bus = self.bus = MessageBus()
        await bus.connect()
        watcher_path = "/StatusNotifierWatcher"
        watcher = bus.get_proxy_object(_WATCHER, watcher_path, await bus.introspect(_WATCHER, watcher_path))
        watcher = watcher.get_interface(_WATCHER)
        if not await watcher.get_is_status_notifier_host_registered():
            return False

        bus.export(_ITEM, self.item)
        bus.export(_MENU, self.menu)
        dbus_name, dbus_path = "org.freedesktop.DBus", "/org/freedesktop/DBus"
        dbus = bus.get_proxy_object(dbus_name, dbus_path, await bus.introspect(dbus_name, dbus_path))
        dbus.get_interface(dbus_name).on_name_owner_changed(self._owner_changed)
        if hasattr(watcher, "on_status_notifier_host_unregistered"):
            watcher.on_status_notifier_host_unregistered(self.on_lost)
        await watcher.call_register_status_notifier_item(_ITEM)
        self._monitor = asyncio.create_task(self._wait_disconnect(bus))
        return True

    def _owner_changed(self, name, old, new):
        if name == _WATCHER and old and old != new:
            self.on_lost()

    async def _wait_disconnect(self, bus):
        try:
            await bus.wait_for_disconnect()
        except Exception:
            pass
        if self.bus is bus:
            self.on_lost()

    def stop(self):
        bus, self.bus = self.bus, None
        if bus is not None:
            bus.disconnect()
        self._monitor = None
