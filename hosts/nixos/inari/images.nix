# Container image pins, one place so scripts/ci/update-docker-digests.sh has a single file to rewrite.
# Each reference is repo[:tag]@sha256:digest; the digest is what makes it reproducible.
{
  sockpuppetbrowser = "dgtlmoon/sockpuppetbrowser@sha256:6f681d418f1fb4215ce3720968790b63fdd2385a087bafd90e37a812f16e66da";
  changedetection = "ghcr.io/dgtlmoon/changedetection.io@sha256:ec6510a6f983c9e472f88ab063c2b74b50d498b39ca57d0a1dd9c6051222b9be";
  sable = "ghcr.io/sableclient/sable-next:dev@sha256:33ed7971c4f92989d61ae0f063d4e121f9276b07c0aa5e69d8a164462122e4fd";
  flaresolverr = "ghcr.io/flaresolverr/flaresolverr@sha256:c80ae007ce2ccdcd217a12426e4f039ef763ff90738c808d38810c3e59323767";
  valheim = "ghcr.io/lloesche/valheim-server@sha256:fde7829b12d39203e155b6209689b70234f8a27d12c4d48baf890cc2ae2c2df3";
  windrose = "indifferentbroccoli/windrose-server-docker@sha256:25c57134d03539b510f8cc6c29f5f82ee03c19c5c0843b214ecc55847949a152";
  audiomuse = "ghcr.io/neptunehub/audiomuse-ai:3.7.2@sha256:e4d28b44eee120a5fc0663022a5cdfc78e8056be7ff6a73441e5bc79ededec1c";
  # AudioMuse-AI is built against PostgreSQL 15.
  audiomuse-postgres = "postgres:15-alpine@sha256:9b8a3e9df409af98166c2faa940273f65a7a09fe4d5639c12027106aaaf3f8c1";
}
