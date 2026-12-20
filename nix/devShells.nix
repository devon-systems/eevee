_: {
  perSystem = {pkgs, ...}: {
    devShells.default = pkgs.mkShell {
      packages = [
        pkgs.alejandra
        pkgs.deadnix
        pkgs.git
        pkgs.jq
        pkgs.just
        pkgs.nixd
        pkgs.python3
        pkgs.ruff
        pkgs.statix
        pkgs.ty
      ];
    };
  };
}
