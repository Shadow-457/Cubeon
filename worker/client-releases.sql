CREATE TABLE IF NOT EXISTS cubeon_client_releases (
  minecraft text NOT NULL,
  version text NOT NULL,
  filename text NOT NULL,
  sha256 text NOT NULL CHECK (sha256 ~ '^[a-f0-9]{64}$'),
  byte_size integer NOT NULL CHECK (byte_size > 0 AND byte_size <= 16777216),
  full_client boolean NOT NULL,
  file_bytes bytea NOT NULL,
  published boolean NOT NULL DEFAULT true,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (minecraft, sha256),
  CHECK (octet_length(file_bytes) = byte_size)
);

-- Existing releases were all Fabric. Keep old pinned downloads available.
ALTER TABLE cubeon_client_releases ADD COLUMN IF NOT EXISTS loader text
  NOT NULL DEFAULT 'fabric' CHECK (loader IN ('fabric', 'fabric-compat', 'quilt', 'forge'));
