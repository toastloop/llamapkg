class Llamapkg < Formula
  desc "Unofficial Linux-native package manager for The Sims 4 mods, Tray items, and saves"
  homepage "https://github.com/toastloop/llamapkg"
  url "https://github.com/toastloop/llamapkg/releases/download/v0.2.0/llamapkg-0.2.0-linux-any.tar.gz"
  version "0.2.0"
  # Update sha256 from SHA256SUMS.txt on each release:
  # sha256 "<SHA256_OF_llamapkg-0.1.0-linux-any.tar.gz>"
  license "MIT"
  head "https://github.com/toastloop/llamapkg.git", branch: "main"

  depends_on "python@3.12"

  def install
    if build.head?
      libexec.install "src/llamapkg"
      pkgshare.install "assets/io.github.toastloop.LlamaPkg.desktop",
                       "assets/io.github.toastloop.LlamaPkg.svg",
                       "assets/io.github.toastloop.LlamaPkg.metainfo.xml"
      python = Formula["python@3.12"].opt_bin/"python3.12"
      (bin/"llamapkg").write <<~SH
        #!/bin/sh
        export PYTHONPATH="#{libexec}${PYTHONPATH:+:$PYTHONPATH}"
        exec "#{python}" -m llamapkg "$@"
      SH
      (bin/"llamapkg-gui").write <<~SH
        #!/bin/sh
        export PYTHONPATH="#{libexec}${PYTHONPATH:+:$PYTHONPATH}"
        exec "#{python}" -m llamapkg gui "$@"
      SH
      generate_completions_from_executable(bin/"llamapkg", "completion", shells: [:bash, :zsh, :fish])
    else
      libexec.install "usr/lib/llamapkg/llamapkg"
      python = Formula["python@3.12"].opt_bin/"python3.12"
      (bin/"llamapkg").write <<~SH
        #!/bin/sh
        export PYTHONPATH="#{libexec}${PYTHONPATH:+:$PYTHONPATH}"
        exec "#{python}" -m llamapkg "$@"
      SH
      (bin/"llamapkg-gui").write <<~SH
        #!/bin/sh
        export PYTHONPATH="#{libexec}${PYTHONPATH:+:$PYTHONPATH}"
        exec "#{python}" -m llamapkg gui "$@"
      SH
      bash_completion.install "usr/share/bash-completion/completions/llamapkg"
      zsh_completion.install "usr/share/zsh/site-functions/_llamapkg"
      fish_completion.install "usr/share/fish/vendor_completions.d/llamapkg.fish"
      pkgshare.install "usr/share/applications/io.github.toastloop.LlamaPkg.desktop",
                       "usr/share/icons/hicolor/scalable/apps/io.github.toastloop.LlamaPkg.svg",
                       "usr/share/metainfo/io.github.toastloop.LlamaPkg.metainfo.xml"
    end
  end

  test do
    assert_match version.to_s, shell_output("#{bin}/llamapkg --version")
  end
end
