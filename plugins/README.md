# JARVIS Local Plugin SDK

Plugins are local extensions that remain behind JARVIS's core permission,
Tool Registry, verification, and lifecycle boundaries. Discovery reads only a
declarative `manifest.json`; plugin code is not imported until compatibility is
valid and every requested permission has been explicitly approved.

An installed plugin directory contains at least:

```text
my_plugin/
├── manifest.json
└── plugin.py
```

Author plugins against `plugins.sdk` and subclass `JarvisPlugin`. Declare tools
with `@plugin_tool`, event handlers with `@subscribe`, and register declarative
widgets through the restricted `PluginContext`. Tools, events, and widgets must
also be listed in the manifest. Settings and key/value storage are isolated
under `storage/plugins/<plugin-id>/`; plaintext secrets are rejected.

`plugins/installed/example_plugin` is the minimum working example. Unknown
plugins remain discovered but disabled. `PluginManager.install()` requires the
approved permission set, `disable()` removes all registrations and revokes the
core grant, and `uninstall()` removes the plugin from the registry without
deleting its code. Online marketplaces, automatic dependency installation,
background services, and update/rollback orchestration are outside this first
local SDK milestone.
