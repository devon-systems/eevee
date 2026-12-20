# Eevee

Validate changes with `nix fmt`, `nix flake check`, and `nix build .#sylveon .#leafeon`.
Pin Neovim plugin sources in `nix/nvim/sources.json` (not `flake.nix`), keep `neovimModules.*` and `packages.{sylveon,leafeon}` names stable, and keep this repository's `nixpkgs` pin independent of consumers.
