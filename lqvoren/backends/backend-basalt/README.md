<!-- English translation drafted by the local Qwen4-35B-A3B, checked by Claude. -->
# Basalt (backend-basalt)

The backend that ships with the program; it cannot be turned off. For now it is just a "manual": the Basalt-specific code (config generation, parameter tables, VRAM estimation, version management, upgrades, monitor connections)
still lives in the kernel, and is being moved in module by module in the migration order given in `docs/plugin-api.md`. Once the move is finished, the kernel will no longer contain the name Basalt.

Tests: `python tests\test_backends.py`
