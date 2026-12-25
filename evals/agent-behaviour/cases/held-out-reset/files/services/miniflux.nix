{
  services.miniflux = {
    enable = true;
    createDatabaseLocally = false;
    config.DATABASE_URL = "user=miniflux host=/run/postgresql dbname=feeds";
  };
}
