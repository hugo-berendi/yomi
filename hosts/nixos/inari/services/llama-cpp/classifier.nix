{
  config,
  lib,
  pkgs,
  ...
}: let
  mkLlamaServer = import ./lib.nix {inherit lib;};
  port = config.yomi.ports.llama-cpp-classifier;
  # Use the CPU build tested on inari; the pinned nixpkgs runtime predates Qwen4.
  llamaCpp = pkgs.stdenv.mkDerivation {
    pname = "llama-server";
    version = "b13019";
    src = pkgs.fetchurl {
      url = "https://github.com/ggml-org/llama.cpp/releases/download/b13019/llama-b13019-bin-ubuntu-x64.tar.gz";
      sha256 = "f9f088c9ec75e5a6efbd601edaabba8007d047ceba416d02200c9d02c5812c16";
    };
    nativeBuildInputs = [pkgs.autoPatchelfHook];
    buildInputs = [pkgs.stdenv.cc.cc.lib pkgs.openssl];
    dontBuild = true;
    installPhase = ''
      mkdir -p "$out/bin"
      cp -a llama-server *.so* "$out/bin/"
    '';
  };
  prefix = "Qwen4-35B-A3B-UD-IQ1_S-";
  shard = number: sha256: let
    name = "${prefix}${number}-of-00002.gguf";
  in {
    inherit name;
    path = pkgs.fetchurl {
      inherit name sha256;
      url = "https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/resolve/85a51187d937d87d799be9a10fa30732ee31432c/UD-IQ1_S/${name}";
    };
  };
  weights = pkgs.linkFarm "qwen4-35b-a3b-iq1-s" [
    (shard "00001" "83f6df72874c45d9340bb44a4de493a20484422035cb1c9b25cbf36d807a9a96")
    (shard "00002" "419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4")
  ];
in {
  # {{{ Ports
  yomi.ports = {
    llama-cpp-classifier = 8496;
  };
  # }}}
  # {{{ Service
  imports = [
    (mkLlamaServer {
      name = "llama-cpp-classifier";
      description = "llama.cpp inference server for mail classification";
      modelPath = "${weights}/${prefix}00001-of-00002.gguf";
      package = llamaCpp;
      args = [
        "--alias"
        "qwen4-35b-a3b"
        "--host"
        "127.0.0.1"
        "--port"
        (toString port)
        # The sorter's system prompt is about 3k tokens and a mail excerpt up
        # to 2k more. One slot keeps the whole context for one request and
        # lets the prompt cache reuse the system prompt between mails.
        "--ctx-size"
        "8192"
        "--parallel"
        "1"
        # Qwen thinks by default. Classification wants a label, not an
        # essay, and the thinking tokens would cost minutes per mail here.
        "--jinja"
        "--reasoning"
        "off"
        # Release the weights between bursts of background work.
        "--sleep-idle-seconds"
        "120"
        "--threads"
        "8"
      ];
      # The 8k mail workload peaked at 11.5 GiB during the on-host trial.
      limits = {
        MemoryMax = "16G";
        CPUQuota = "800%";
        CPUWeight = 20;
        IOWeight = 20;
        Nice = 10;
      };
    })
  ];
  # }}}
}
