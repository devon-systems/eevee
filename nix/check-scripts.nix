_: {
  perSystem = {
    lib,
    pkgs,
    system,
    ...
  }: let
    isLinux = lib.hasSuffix "-linux" system;
  in {
    checks = lib.optionalAttrs isLinux {
      script-tests = pkgs.runCommand "eevee-script-tests" {} ''
        ${pkgs.python3}/bin/python3 ${../scripts}/test-update-plugins.py -v
        touch $out
      '';

      renovate-config =
        pkgs.runCommand "eevee-renovate-config" {
          nativeBuildInputs = [pkgs.check-jsonschema];
        } ''
          check-jsonschema --builtin-schema vendor.renovate ${../renovate.json}
          touch $out
        '';
    };
  };
}
