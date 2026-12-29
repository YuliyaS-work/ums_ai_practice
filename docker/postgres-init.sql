-- Local development and CI only. Production passwords come from the deployment.
CREATE ROLE migrator LOGIN PASSWORD 'migrator';
CREATE ROLE app LOGIN PASSWORD 'app';
CREATE ROLE retention LOGIN PASSWORD 'retention';
CREATE DATABASE ums OWNER migrator;
CREATE DATABASE ums_test OWNER migrator;
