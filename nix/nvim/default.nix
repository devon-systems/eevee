{
  inputs,
  lib,
  ...
}: let
  pluginSources = builtins.fromJSON (builtins.readFile ./sources.json);

  mkPluginSources = pkgs:
    (lib.mapAttrs (
        _: spec:
          pkgs.vimUtils.buildVimPlugin {
            pname = spec.packageName;
            version =
              if spec ? ref && spec.ref != null
              then spec.ref
              else "unstable-${builtins.substring 0 7 spec.rev}";
            src = pkgs.fetchFromGitHub {
              inherit (spec) owner repo rev hash;
            };
            doCheck = false;
          }
      )
      pluginSources)
    // {
      blinkCmp = inputs.nvf.packages.${pkgs.stdenv.hostPlatform.system}.blink-cmp;
    };

  mkModuleOption = description:
    lib.mkOption {
      type = lib.types.deferredModule;
      default = {};
      inherit description;
    };
in {
  options.flake.neovimModules = {
    ai = mkModuleOption "AI assistant integration.";
    ansible = mkModuleOption "Ansible language support.";
    astronvim = mkModuleOption "AstroNvim configuration.";
    astrocommunity = mkModuleOption "AstroCommunity imports.";
    base = mkModuleOption "Shared Eevee module options and plugin packages.";
    build = mkModuleOption "Build-system language support.";
    completion = mkModuleOption "Completion and snippet support.";
    configLanguages = mkModuleOption "Configuration language support.";
    core = mkModuleOption "Astrocore settings and mappings.";
    debugging = mkModuleOption "Debug adapter support.";
    extraPackages = mkModuleOption "Language servers and command-line tools.";
    formatting = mkModuleOption "Formatting and diagnostics.";
    go = mkModuleOption "Go language support.";
    git = mkModuleOption "Git integration.";
    jvm = mkModuleOption "JVM language support.";
    lsp = mkModuleOption "Astrolsp settings.";
    lua = mkModuleOption "Lua language support.";
    mason = mkModuleOption "Mason integration.";
    nix = mkModuleOption "Nix language support.";
    otherLanguages = mkModuleOption "Additional language support.";
    plugins = mkModuleOption "Extra Lazy plugin specifications.";
    python = mkModuleOption "Python language support.";
    resession = mkModuleOption "Resession configuration.";
    rust = mkModuleOption "Rust language support.";
    shell = mkModuleOption "Shell language support.";
    terminal = mkModuleOption "Terminal integration.";
    treesitter = mkModuleOption "Tree-sitter configuration.";
    ui = mkModuleOption "Astroui and theme settings.";
    web = mkModuleOption "Web language support.";
  };

  config.flake.neovimModules.base = {
    lib,
    pkgs,
    config,
    ...
  }: let
    toLua = value: lib.generators.toLua {} value;
  in {
    options.eevee.plugins = lib.mkOption {
      type = lib.types.attrsOf (lib.types.listOf lib.types.anything);
      default = {};
      description = "Lazy plugin specs keyed by eevee.pluginOrder.";
    };
    options.eevee.sources = lib.mkOption {
      type = lib.types.attrsOf lib.types.package;
      default = {};
      description = "Vim plugin packages used by Lazy.nvim.";
    };
    options.eevee.pluginOrder = lib.mkOption {
      type = lib.types.listOf lib.types.str;
      default = [];
      description = "Load order for eevee.plugins.";
    };
    options.eevee.pluginSpecs = lib.mkOption {
      type = lib.types.listOf lib.types.anything;
      default = [];
      description = "AstroNvim Lazy plugin specs in load order.";
    };
    options.eevee.lazyOptions = lib.mkOption {
      type = lib.types.attrs;
      default = {};
      description = "Lazy.nvim options.";
    };
    options.eevee.grammarBundle = lib.mkOption {
      type = lib.types.package;
      default = pkgs.emptyDirectory;
      description = "Symlinked Tree-sitter grammars and queries.";
    };
    options.eevee.grammarPackages = lib.mkOption {
      type = lib.types.listOf lib.types.package;
      default = [];
      description = "Tree-sitter grammars.";
    };
    options.eevee.treesitter = lib.mkOption {
      type = lib.types.package;
      default = pkgs.emptyDirectory;
      description = "nvim-treesitter with its grammars.";
    };
    options.eevee.resessionOpts = lib.mkOption {
      type = lib.types.attrs;
      default = {};
      description = "Resession opts.";
    };
    options.eevee.astroNvimOpts = lib.mkOption {
      type = lib.types.attrs;
      default = {};
      description = "AstroNvim opts.";
    };
    options.eevee.astroCoreOpts = lib.mkOption {
      type = lib.types.attrs;
      default = {};
      description = "Astrocore opts.";
    };
    options.eevee.astroLspOpts = lib.mkOption {
      type = lib.types.submodule {
        freeformType = lib.types.attrs;
        options.servers = lib.mkOption {
          type = lib.types.listOf lib.types.str;
          default = [];
          description = "Language servers enabled by the language modules.";
        };
      };
      default = {};
      description = "Astrolsp opts.";
    };
    options.eevee.astroUiOpts = lib.mkOption {
      type = lib.types.attrs;
      default = {};
      description = "Astroui opts.";
    };

    config = {
      vim = {
        lazy = {
          enable = false;
          enableLznAutoRequire = false;
        };
        treesitter = {
          enable = true;
          grammars = config.eevee.grammarPackages;
        };
        startPlugins = [config.eevee.sources.lazyNvim config.eevee.treesitter config.eevee.grammarBundle] ++ config.eevee.grammarPackages;
        luaConfigRC.eevee = inputs.nvf.lib.nvim.dag.entryAfter ["mappings"] ''
          require("lazy").setup(${toLua config.eevee.pluginSpecs}, ${toLua config.eevee.lazyOptions})
          require("resession").setup(${toLua config.eevee.resessionOpts})
          vim.opt.rtp:prepend("${toString config.eevee.grammarBundle}")

          local treesitter_group = vim.api.nvim_create_augroup("eevee_treesitter", { clear = true })
          local enable_treesitter = function(args)
            if vim.bo[args.buf].filetype ~= "" then pcall(vim.treesitter.start, args.buf) end
          end
          vim.api.nvim_create_autocmd("FileType", {
            group = treesitter_group,
            callback = enable_treesitter,
          })
          for _, bufnr in ipairs(vim.api.nvim_list_bufs()) do
            enable_treesitter { buf = bufnr }
          end
        '';
      };
      eevee.pluginSpecs = lib.concatLists (map (name: config.eevee.plugins.${name} or []) config.eevee.pluginOrder);
      eevee.sources = mkPluginSources pkgs;
    };
  };
}
