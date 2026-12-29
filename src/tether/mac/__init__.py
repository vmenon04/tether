"""Tether's services run natively on a Mac: launchd starts them, Homebrew supplies Postgres
and Grafana. Standard library only, and nothing here imports the rest of tether: it starts
the same programs the containers run. Docker Compose is the other way to run them."""
