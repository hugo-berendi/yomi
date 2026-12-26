{ ... }:
{
  virtualisation.oci-containers.containers.reader = {
    image = "example.invalid/reader:1.0";
    volumes = [ "${./reader-settings}:/app/settings:ro" ];
  };
}
