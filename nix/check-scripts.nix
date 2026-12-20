_: {
  perSystem = {pkgs, ...}: {
    checks.script-tests = pkgs.runCommand "eevee-script-tests" {} ''
      ${pkgs.python3}/bin/python3 ${../scripts}/test-update-plugins.py -v
      touch "$out"
    '';
  };
}
