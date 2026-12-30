export type ProfileVersion = {
  id: string;
  guidelines: string;
  references: { url: string; notes: string }[];
  created_at: string;
};

export type VideoProfile = {
  id: string;
  name: string;
  active_version_id: string;
  versions: ProfileVersion[];
};
