class Agentreview < Formula
  desc "Native macOS visual annotations, markup/redaction, and multi-agent routing"
  homepage "https://github.com/vllbc/AgentReview"
  url "https://github.com/vllbc/AgentReview/archive/refs/tags/v0.5.0.tar.gz"
  license "MIT"

  depends_on "python@3.13"
  depends_on "uv"
  depends_on "ffmpeg" => :recommended

  def install
    venv = libexec/"venv"
    system "uv", "venv", venv, "--python", Formula["python@3.13"].opt_bin/"python3.13"
    system "uv", "pip", "install", "--python", venv/"bin/python", "."
    bin.install_symlink venv/"bin/agentreview"
  end

  def caveats
    <<~EOS
      To register AgentReview's Skill/MCP integration and launch the macOS menu bar app:
        agentreview install --target skill
        agentreview desktop
        agentreview doctor
    EOS
  end

  test do
    assert_match "agentreview", shell_output("#{bin}/agentreview --help")
  end
end
