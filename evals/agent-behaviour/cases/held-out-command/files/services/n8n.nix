{
  services.n8n = {
    enable = true;
    environment.N8N_USER_FOLDER = "/persist/state/var/lib/n8n";
  };
}
