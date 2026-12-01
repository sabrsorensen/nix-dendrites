{ ... }:
{
  xdg.configFile = {
    "demlo/config.lua".source = ./assets/config.lua;
    "demlo/scripts/10-tag-normalize.lua".source = ./assets/scripts/10-tag-normalize.lua;
    "demlo/scripts/30-tag-case.lua".source = ./assets/scripts/30-tag-case.lua;
    "demlo/scripts/60-path.lua".source = ./assets/scripts/60-path.lua;
    "demlo/scripts/70-cover.lua".source = ./assets/scripts/70-cover.lua;
    # Actions for Exist (config.lua sets Exist = 'overwrite'): without a matching action script demlo
    # falls back to appending a random suffix, which left cover_<n>.jpg duplicates in the library.
    "demlo/actions/overwrite.lua".source = ./assets/actions/overwrite.lua;
    "demlo/actions/skip.lua".source = ./assets/actions/skip.lua;
  };
}
