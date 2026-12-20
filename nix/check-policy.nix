{inputs, ...}: {
  perSystem = {
    lib,
    pkgs,
    system,
    ...
  }: let
    astGrepSource = lib.fileset.toSource {
      root = ../.;
      fileset = lib.fileset.unions [
        ../flake.nix
        (lib.fileset.fileFilter (file: file.hasExt "nix") ./.)
      ];
    };
    scriptsSource = lib.fileset.toSource {
      root = ../.;
      fileset = ../scripts;
    };
  in {
    checks = {
      ci-policy = inputs.dvnpkgs.lib.hygiene.mkCiPolicyCheck {
        inherit lib pkgs system;
        workflowsDir = ../.github/workflows;
      };

      ast-grep = inputs.dvnpkgs.lib.hygiene.mkAstGrepCheck {
        inherit lib pkgs;
        src = astGrepSource;
        profiles = ["core"];
      };

      scripts-typecheck = inputs.dvnpkgs.lib.hygiene.mkScriptsTypecheck {
        inherit lib pkgs;
        src = scriptsSource;
      };

      renovate-config = inputs.dvnpkgs.lib.hygiene.mkRenovateCheck {
        inherit pkgs;
        renovateConfig = ../renovate.json;
      };
    };
  };
}
