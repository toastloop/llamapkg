{
  description = "LlamaPkg — Unofficial Linux-native package manager for The Sims 4 mods, Tray items, and saves";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
  };

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" ];
      forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});

      mkLlamaPkg = pkgs: { toolkit ? "gtk" }:
        let
          python = pkgs.python312;
          commonMeta = with pkgs.lib; {
            description = "Unofficial Linux-native package manager for The Sims 4 mods, Tray items, and saves";
            homepage = "https://github.com/toastloop/llamapkg";
            license = licenses.mit;
            mainProgram = "llamapkg";
            platforms = platforms.linux;
          };
        in
        python.pkgs.buildPythonApplication {
          pname = if toolkit == "gtk" then "llamapkg" else "llamapkg-${toolkit}";
          version = "0.4.0";
          pyproject = true;
          src = self;

          build-system = [ python.pkgs.setuptools ];

          nativeBuildInputs = [
            pkgs.installShellFiles
          ]
          ++ pkgs.lib.optionals (toolkit == "gtk") [
            pkgs.wrapGAppsHook4
            pkgs.gobject-introspection
          ]
          ++ pkgs.lib.optionals (toolkit == "qt") [
            pkgs.qt6.wrapQtAppsHook
          ];

          buildInputs =
            pkgs.lib.optionals (toolkit == "gtk") [
              pkgs.gtk4
              pkgs.libadwaita
              pkgs.librsvg
            ]
            ++ pkgs.lib.optionals (toolkit == "qt") [
              pkgs.qt6.qtbase
              pkgs.qt6.qtsvg
              pkgs.qt6.qtwayland
            ];

          dependencies =
            pkgs.lib.optionals (toolkit == "gtk") [
              python.pkgs.pygobject3
            ]
            ++ pkgs.lib.optionals (toolkit == "qt") [
              python.pkgs.pyqt6
            ];

          # Ensure 7z, ffmpeg, and notify-send are available at runtime.
          makeWrapperArgs = [
            "--prefix" "PATH" ":" (pkgs.lib.makeBinPath [
              pkgs.p7zip
              pkgs.ffmpeg
              pkgs.libnotify
              pkgs.xdg-utils
            ])
          ];

          postInstall = ''
            install -Dm644 assets/io.github.toastloop.LlamaPkg.desktop \
              "$out/share/applications/io.github.toastloop.LlamaPkg.desktop"
            install -Dm644 assets/io.github.toastloop.LlamaPkg.svg \
              "$out/share/icons/hicolor/scalable/apps/io.github.toastloop.LlamaPkg.svg"
            install -Dm644 assets/io.github.toastloop.LlamaPkg.metainfo.xml \
              "$out/share/metainfo/io.github.toastloop.LlamaPkg.metainfo.xml"

            installShellCompletion --cmd llamapkg \
              --bash <(PYTHONPATH=src ${python.interpreter} -m llamapkg completion bash) \
              --zsh <(PYTHONPATH=src ${python.interpreter} -m llamapkg completion zsh) \
              --fish <(PYTHONPATH=src ${python.interpreter} -m llamapkg completion fish)
          '';

          # Keep Nix builds fast & reproducible; full suite runs in CI/devShell.
          doCheck = false;

          meta = commonMeta;
        };
    in
    {
      packages = forAllSystems (pkgs: rec {
        llamapkg = mkLlamaPkg pkgs { toolkit = "gtk"; };
        llamapkg-qt = mkLlamaPkg pkgs { toolkit = "qt"; };
        llamapkg-cli = mkLlamaPkg pkgs { toolkit = "cli"; };
        default = llamapkg;
      });

      apps = forAllSystems (pkgs: {
        default = {
          type = "app";
          program = "${self.packages.${pkgs.system}.default}/bin/llamapkg";
        };
        gui = {
          type = "app";
          program = "${self.packages.${pkgs.system}.default}/bin/llamapkg-gui";
        };
      });

      devShells = forAllSystems (pkgs: {
        default = pkgs.mkShell {
          packages = [
            (pkgs.python312.withPackages (ps: [
              ps.pyqt6
              ps.pygobject3
              ps.setuptools
            ]))
            pkgs.gtk4
            pkgs.libadwaita
            pkgs.gobject-introspection
            pkgs.qt6.qtsvg
            pkgs.librsvg
            pkgs.p7zip
            pkgs.ffmpeg
            pkgs.libnotify
            pkgs.desktop-file-utils
            pkgs.dpkg
            pkgs.libarchive
            pkgs.zstd
          ];
          shellHook = ''
            export PYTHONPATH="$PWD/src''${PYTHONPATH:+:$PYTHONPATH}"
          '';
        };
      });
    };
}
