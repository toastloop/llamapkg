Name:           llamapkg
Version:        %{?_llamapkg_version}%{!?_llamapkg_version:0.4.0}
Release:        %{?_llamapkg_release}%{!?_llamapkg_release:1}%{?dist}
Summary:        A Linux-native package manager for The Sims 4 mods, Tray items, and saves
License:        MIT
URL:            https://github.com/toastloop/LlamaPkg
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch

Requires:       python3 >= 3.11
Recommends:     python3-pyqt6
Recommends:     python3-gobject
Recommends:     gtk4
Recommends:     libadwaita
Recommends:     p7zip
Recommends:     libnotify

%description
LlamaPkg is an unofficial, fan-made, Linux-native package manager for
The Sims 4 (Steam/Proton, Flatpak Steam, Heroic, Lutris, and Bottles).
It manages Mods/, Tray/, and saves/ via staged symlinks, deep DBPF 2.1
conflict and priority rules, reversible CC bundling, CurseForge/Patreon/web
update tracking, and CLI, curses TUI, Qt6, and GTK4/libadwaita interfaces.

%prep
%autosetup -n %{name}-%{version}

%build
# Pure Python stdlib package — no compiled extension build step required.

%install
rm -rf %{buildroot}
install -dm755 %{buildroot}%{_prefix}/lib/%{name}
cp -a src/llamapkg %{buildroot}%{_prefix}/lib/%{name}/llamapkg

install -dm755 %{buildroot}%{_bindir}
cat <<'EOF' > %{buildroot}%{_bindir}/llamapkg
#!/bin/sh
export PYTHONPATH="%{_prefix}/lib/%{name}${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m llamapkg "$@"
EOF
chmod 0755 %{buildroot}%{_bindir}/llamapkg

cat <<'EOF' > %{buildroot}%{_bindir}/llamapkg-gui
#!/bin/sh
export PYTHONPATH="%{_prefix}/lib/%{name}${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m llamapkg gui "$@"
EOF
chmod 0755 %{buildroot}%{_bindir}/llamapkg-gui

install -Dm644 assets/io.github.toastloop.LlamaPkg.desktop \
  %{buildroot}%{_datadir}/applications/io.github.toastloop.LlamaPkg.desktop
install -Dm644 assets/io.github.toastloop.LlamaPkg.svg \
  %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/io.github.toastloop.LlamaPkg.svg
install -Dm644 assets/io.github.toastloop.LlamaPkg.metainfo.xml \
  %{buildroot}%{_datadir}/metainfo/io.github.toastloop.LlamaPkg.metainfo.xml

PYTHONPATH=src python3 -m llamapkg completion bash > llamapkg.bash
PYTHONPATH=src python3 -m llamapkg completion zsh > _llamapkg
PYTHONPATH=src python3 -m llamapkg completion fish > llamapkg.fish
install -Dm644 llamapkg.bash %{buildroot}%{_datadir}/bash-completion/completions/llamapkg
install -Dm644 _llamapkg %{buildroot}%{_datadir}/zsh/site-functions/_llamapkg
install -Dm644 llamapkg.fish %{buildroot}%{_datadir}/fish/vendor_completions.d/llamapkg.fish

%files
%license LICENSE
%doc README.md
%{_bindir}/llamapkg
%{_bindir}/llamapkg-gui
%{_prefix}/lib/%{name}/
%{_datadir}/applications/io.github.toastloop.LlamaPkg.desktop
%{_datadir}/icons/hicolor/scalable/apps/io.github.toastloop.LlamaPkg.svg
%{_datadir}/metainfo/io.github.toastloop.LlamaPkg.metainfo.xml
%{_datadir}/bash-completion/completions/llamapkg
%{_datadir}/zsh/site-functions/_llamapkg
%{_datadir}/fish/vendor_completions.d/llamapkg.fish

%changelog
* Tue Dec 29 2026 toastloop <https://github.com/toastloop/llamapkg> - 0.4.0-1
- Release LlamaPkg 0.4.0

* Tue Dec 29 2026 toastloop <https://github.com/toastloop/llamapkg> - 0.3.0-1
- Release LlamaPkg 0.3.0

* Tue Dec 29 2026 toastloop <https://github.com/toastloop/llamapkg> - 0.2.2-1
- Release LlamaPkg 0.2.2

* Tue Dec 29 2026 toastloop <https://github.com/toastloop/llamapkg> - 0.2.1-1
- Release LlamaPkg 0.2.1

* Tue Dec 29 2026 toastloop <https://github.com/toastloop/llamapkg> - 0.2.0-1
- Release LlamaPkg 0.2.0

* Mon Dec 28 2026 toastloop <https://github.com/toastloop/LlamaPkg> - 0.1.0-1
- Initial RPM package for LlamaPkg
