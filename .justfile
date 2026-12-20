_default:
    @just --list

# Update selected inputs, or every input when none are specified
[group('flake')]
update *inputs:
    nix flake update {{ inputs }} --commit-lock-file

[group('flake')]
update-nixpkgs: (update "nixpkgs")

[group('plugins')]
update-plugins mode="all":
    python3 scripts/update-plugins.py --mode {{ mode }}

[group('checks')]
fmt:
    nix fmt

[group('checks')]
check:
    nix flake check

[group('checks')]
build:
    nix build .#sylveon .#leafeon

[group('checks')]
test-scripts:
    python3 scripts/test-update-plugins.py -v
