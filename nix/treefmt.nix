_: {
  perSystem.treefmt.config = {
    programs = {
      actionlint.enable = true;
      alejandra.enable = true;
      deadnix.enable = true;
      prettier.enable = true;
      shellcheck.enable = true;
      shfmt.enable = true;
      statix.enable = true;
      yamllint = {
        enable = true;
        settings.rules = {
          anchors = {forbid-undeclared-aliases = true;};
          key-duplicates = "enable";
        };
      };
    };
  };
}
