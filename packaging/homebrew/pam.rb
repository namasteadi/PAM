# Homebrew formula template for a tap repo (github.com/namasteadi/homebrew-pam), so people can run:
#   brew install namasteadi/pam/pam && pam setup
#
# On each release: set url and sha256 to the new PyPI sdist
# (curl -sL <url> | shasum -a 256), and refresh the resource blocks with
# `brew update-python-resources pam` if dependencies changed.
class Pam < Formula
  include Language::Python::Virtualenv

  desc "Local-first memory for your work: remembers what you read and nudges you when you repeat it"
  homepage "https://github.com/namasteadi/PAM"
  url "https://files.pythonhosted.org/packages/source/p/pam-memory/pam_memory-0.1.0.tar.gz"
  sha256 "REPLACE_WITH_SDIST_SHA256"
  license "Apache-2.0"

  depends_on "python@3.12"
  depends_on "postgresql@18"
  depends_on "pgvector"
  depends_on "ollama"

  # Python dependencies: generate with `brew update-python-resources pam`.

  def install
    virtualenv_install_with_resources
  end

  def caveats
    <<~EOS
      Finish setup (database, models, background service, Chrome extension):
        pam setup
    EOS
  end

  test do
    assert_match "usage: pam", shell_output("#{bin}/pam --help")
  end
end
