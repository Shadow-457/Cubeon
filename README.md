<h1 align="center">Cubeon Launcher!</h1>

<p align="center">A free & trusted Minecraft Java Edition launcher.</p>

<p align="center">
  <a href="https://github.com/cubeon-mc/cubeon_launcher/releases"><img src="https://img.shields.io/github/v/release/cubeon-mc/cubeon_launcher?include_prereleases&amp;style=flat-square&amp;label=VERSION&amp;color=8a2be2&amp;labelColor=555555" alt="Latest Cubeon release" height="28"></a>
  <img src="https://img.shields.io/badge/MINECRAFT-Java_Edition-64a900?style=flat-square&amp;labelColor=555555" alt="Minecraft Java Edition" height="28">
  <img src="https://img.shields.io/badge/PLATFORM-Windows_%7C_Linux-909090?style=flat-square&amp;labelColor=555555" alt="Windows and Linux" height="28">
</p>

<p align="center">
  <a href="https://www.ylet.online/">Official website</a> ·
  <a href="https://www.ylet.online/about">About Cubeon</a> ·
  <a href="https://www.ylet.online/download">Download</a> ·
  <a href="docs/README.md">Documentation</a> ·
  <a href="CONTRIBUTING.md">Contributing</a> ·
  <a href="SECURITY.md">Security</a>
</p>

<p align="center">
  <img src="https://www.ylet.online/assets/cubeon-play.webp" width="1100" alt="Cubeon's Play screen, using the screenshot published on the website.">
</p>

**Cubeon Launcher** (also called **Cubion Minecraft Launcher**) is a free & trusted,
GPL-3.0 open-source desktop launcher for **Minecraft Java Edition**.
It comes with 6 types of modloader including Fabric, Quilt, Vannila, Neoforge, Forge and lastly horizon rust.
The official website is **https://www.ylet.online/** and this is its official
source repository. Cubeon manages game installations, modded instances,
cosmetics, and local servers. It is built with Python and Flet for Linux and Windows. macOS downloads are
unavailable while the platform remains untested.

## Capabilities

- Install Minecraft releases and snapshots, and switch between saved instances.
- Manage Vanilla, Fabric, Quilt, Forge, and NeoForge configurations.
- Browse mods and modpacks, with instance-specific mods, resource packs, and shaders.
- Preview skins and capes in 3D, and manage a local cosmetics library.
- Track playtime and compare activity in the Stats tab.
- Manage local Minecraft servers.

<p align="center">
  <img src="https://www.ylet.online/assets/cubeon-cosmetics.webp" width="1100" alt="Cubeon shoulder companion and back cosmetics rendered on a Minecraft player.">
</p>

Skins, shoulder companions, and back items, together in game.

Friends-enabled builds also include chat, presence, and in-game integration.
Feature availability can differ between development and public builds.

Cubeon starts with a local player profile. On compatible modded Java instances,
In-Game Account Switcher lets you sign in with a Microsoft account that has
Minecraft Java Edition before joining a server.
Mods require a compatible loader; Vanilla supports resource packs but does
not run mods or shader packs on its own.

## Getting started

Get the build for your operating system from the
[download page](https://www.ylet.online/download).
See [User guide](docs/user-guide.md) for first launch, updates, and
troubleshooting. Python is not required for packaged builds.

## Run from source

Use Python 3.11, the version used by CI, and a desktop session.

```bash
git clone https://github.com/cubeon-mc/cubeon_launcher.git
cd cubeon_launcher
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py
```

On Windows, use `python` to create the environment and activate it with
`.\.venv\Scripts\Activate.ps1` in PowerShell.

The dependency file pins Flet to `0.86.x`. Use the virtual environment rather
than an unrelated system installation. Additional tools and platform notes
are in [Development setup](docs/development/setup.md).

## Development

Run these commands from the repository root, in the virtual environment:

```bash
python tools/test_mega_smoke.py
```

The smoke gate checks Python source, contracts, and headless UI behavior.
Add `--suites` to run its registered regression suites. Java tooling is only
needed for the optional in-game integration checks.

- [Contribution guide](CONTRIBUTING.md)
- [Testing](docs/development/testing.md)
- [Architecture](docs/architecture/overview.md)
- [Builds and releases](docs/release/build.md)

## Support and security

Report reproducible bugs through [GitHub Issues](https://github.com/cubeon-mc/cubeon_launcher/issues).
Include your Cubeon version, operating system, and steps to reproduce.
Use the [contribution guide](CONTRIBUTING.md) for feature proposals and pull requests.

Security vulnerabilities should be reported privately, not in public issues.
See the [security policy](SECURITY.md) for the reporting channel and required details.

## Related repositories

Cubeon is split into focused repositories under the
[cubeon-mc](https://github.com/cubeon-mc) organization:
[launcher](https://github.com/cubeon-mc/cubeon_launcher) (this repository),
[client](https://github.com/cubeon-mc/cubeon_client),
[website and backend, including Cubeon Bench](https://github.com/cubeon-mc/cubeon_web),
with the Bench source at [`cubeon-bench/`](https://github.com/cubeon-mc/cubeon_web/tree/main/cubeon-bench).

## License

Cubeon is licensed under the [GNU General Public License v3.0](LICENSE).
Third-party components retain their own licenses.

Cubeon is not affiliated with Mojang or Microsoft. Minecraft is a trademark
of Mojang Studios.
