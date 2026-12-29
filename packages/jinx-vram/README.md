# jinx-vram

Residency broker for one GPU shared by several model roles: fits-or-smaller, never evict, release after idle.

Source: `services/jinx_vram`. Stage an installable tree with `python scripts/build_packages.py`, which also fails if the module imports anything from `services/`.
