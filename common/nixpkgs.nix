{outputs, ...}: {
  nixpkgs = {
    # Add all overlays defined in the overlays directory
    overlays = builtins.attrValues outputs.overlays;

    config.allowUnfree = true;
  };
}
