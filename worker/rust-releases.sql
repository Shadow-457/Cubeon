CREATE TABLE IF NOT EXISTS cubeon_rust_artifacts (
  build text NOT NULL,
  platform text NOT NULL,
  filename text NOT NULL,
  sha256 text NOT NULL CHECK (sha256 ~ '^[a-f0-9]{64}$'),
  byte_size bigint NOT NULL CHECK (byte_size > 0 AND byte_size <= 1073741824),
  chunk_size integer NOT NULL DEFAULT 1048576 CHECK (chunk_size = 1048576),
  published boolean NOT NULL DEFAULT false,
  PRIMARY KEY (build, platform, sha256)
);
CREATE TABLE IF NOT EXISTS cubeon_rust_chunks (
  build text NOT NULL,
  platform text NOT NULL,
  sha256 text NOT NULL,
  chunk_index integer NOT NULL CHECK (chunk_index >= 0),
  chunk_sha256 text NOT NULL CHECK (chunk_sha256 ~ '^[a-f0-9]{64}$'),
  file_bytes bytea NOT NULL CHECK (octet_length(file_bytes) BETWEEN 1 AND 1048576),
  PRIMARY KEY (build, platform, sha256, chunk_index),
  FOREIGN KEY (build, platform, sha256) REFERENCES cubeon_rust_artifacts(build, platform, sha256)
);
CREATE TABLE IF NOT EXISTS cubeon_rust_releases (
  build text PRIMARY KEY,
  manifest jsonb NOT NULL,
  published boolean NOT NULL DEFAULT false,
  updated_at timestamptz NOT NULL DEFAULT now()
);
