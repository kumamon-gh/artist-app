import json
import os
import re
import sys
import requests

from normalize_artists import normalize, dump_text

# GitHub Actions の Secrets から環境変数として渡される（update.yml 参照）
CLIENT_ID = os.environ.get("SPOTIFY_CLIENT_ID")
CLIENT_SECRET = os.environ.get("SPOTIFY_CLIENT_SECRET")

def get_spotify_token():
    url = "https://accounts.spotify.com/api/token"
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    data = {
        "grant_type": "client_credentials",
        "client_id": CLIENT_ID,
        "client_secret": CLIENT_SECRET,
    }
    res = requests.post(url, headers=headers, data=data)
    if res.status_code == 200:
        return res.json().get("access_token")
    print(f"Token取得失敗: {res.status_code} - {res.text}")
    return None

def search_this_is_playlist(artist_info, token):
    name = artist_info.get("name", "").strip()

    # ローマ字候補。配列、または "," "/" "、" 区切りの文字列に対応する
    romaji_raw = artist_info.get("romaji") or ""
    items = romaji_raw if isinstance(romaji_raw, list) else re.split(r"[,/、]", str(romaji_raw))
    romaji_list = [str(r).strip().lower() for r in items if str(r).strip()]
    
    search_url = "https://api.spotify.com/v1/search"
    # 日本語のプレイリスト名で検索結果が返るよう、言語を日本語優先にする
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept-Language": "ja;q=1.0, en;q=0.5"
    }
    
    # 日本語名 → ローマ字名の順に検索する（見つかった時点で返す）
    queries = [f"This Is {name}"]
    for r in romaji_list:
        queries.append(f"This Is {r}")

    for query in queries:
        # market=JP：日本で聴ける公式プレイリストに絞る
        params = {"q": query, "type": "playlist", "limit": 10, "market": "JP"}
        res = requests.get(search_url, headers=headers, params=params)
        if res.status_code != 200:
            print(f"  検索失敗 {res.status_code}: {query}")
            continue

        data = res.json()
        playlists = data.get("playlists", {}).get("items", [])

        for pl in playlists:
            if not pl:
                continue
            
            owner_id = pl.get("owner", {}).get("id", "")
            pl_name = pl.get("name", "").strip().lower()

            # 他人が作った似た名前のプレイリストを除くため、
            # Spotify公式（owner_idがspotify）かつ "this is" を含むものだけを採用する
            if owner_id == "spotify" and "this is" in pl_name:
                # 別のアーティストのプレイリストを拾わないよう、
                # プレイリスト名に日本語名またはローマ字名が含まれることも確認する
                check_targets = [name.lower()] + romaji_list
                for target in check_targets:
                    if target and target in pl_name:
                        return pl.get("external_urls", {}).get("spotify")

    return None

def search_artist_id(artist_info, token, used_ids):
    """名前が完全一致するSpotifyアーティストが1件だけの時に、そのIDを返す。
    同名の別人を取り違えないよう、複数該当・未該当の時は None（手動で入れる）"""
    name = artist_info.get("name", "").strip()
    if not name:
        return None
    headers = {"Authorization": f"Bearer {token}", "Accept-Language": "ja;q=1.0, en;q=0.5"}
    params = {"q": name, "type": "artist", "limit": 5, "market": "JP"}
    res = requests.get("https://api.spotify.com/v1/search", headers=headers, params=params)
    if res.status_code != 200:
        print(f"  ID検索失敗 {res.status_code}: {name}")
        return None
    key = name.lower().replace(" ", "")
    items = res.json().get("artists", {}).get("items", [])
    # 他のアーティストが既に使っているID（used_ids）は除く（重複エラー防止）
    hits = [it for it in items
            if it and it.get("name", "").lower().replace(" ", "") == key
            and it.get("id") not in used_ids]
    if len(hits) != 1:
        print(f"  ID補完なし（一致{len(hits)}件）: {name}")
    return hits[0]["id"] if len(hits) == 1 else None

NEW_PATH = "new_artists.json"

def load_new_entries():
    """new_artists.json を読む。[ ] 無し・末尾の , 付きの貼り付けにも対応する"""
    if not os.path.exists(NEW_PATH):
        return []
    with open(NEW_PATH, "r", encoding="utf-8") as f:
        raw = f.read().replace("\ufeff", "").strip()
    if not raw:
        return []
    if not raw.startswith("["):
        raw = "[" + raw.rstrip().rstrip(",") + "]"
    raw = re.sub(r",\s*\]\s*$", "]", raw)
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        lines = raw.split("\n")
        print(f"{NEW_PATH} の書式エラー: {e}")
        for n in range(max(1, e.lineno - 3), min(len(lines), e.lineno + 1) + 1):
            print(f"{n:>5}: {lines[n - 1]!r}")
        sys.exit(f"{NEW_PATH} の書式を直してください")
    if not isinstance(data, list):
        sys.exit(f"{NEW_PATH} は配列（または { '{...}' } の並び）にしてください")
    return data

def merge_new_entries(artists, new_entries):
    """重複していないものだけを artists に追加し、追加できなかったものを返す"""
    names = {str(a.get("name", "")).strip() for a in artists}
    sids = {a.get("spotify_artist_id") for a in artists if a.get("spotify_artist_id")}
    leftover = []
    for e in new_entries:
        if not isinstance(e, dict):
            print("WARN : オブジェクトではない要素をスキップしました")
            leftover.append(e)
            continue
        name = str(e.get("name") or "").strip()
        sid = str(e.get("spotify_artist_id") or "").strip()
        if not name:
            print("WARN : name が空の要素をスキップしました")
            leftover.append(e)
        elif name in names or (sid and sid in sids):
            print(f"WARN : 重複のため追加しませんでした: {name}")
            leftover.append(e)
        else:
            e["name"] = name
            artists.append(e)
            names.add(name)
            if sid:
                sids.add(sid)
            print(f"INFO : 追加: {name}")
    return leftover

def main():
    json_path = "artists.json"
    if not os.path.exists(json_path):
        print(f"{json_path} が見つかりません。")
        return

    with open(json_path, "r", encoding="utf-8") as f:
        original_text = f.read()

    try:
        parsed = json.loads(original_text)
    except json.JSONDecodeError as e:
        # 見えない文字（NBSP等）が原因のことがあるため、前後の行を repr で表示する
        lines = original_text.split("\n")
        print(f"JSONの書式エラー: {e}")
        for n in range(max(1, e.lineno - 3), min(len(lines), e.lineno + 1) + 1):
            print(f"{n:>5}: {lines[n - 1]!r}")
        sys.exit("artists.json の書式を直してください")

    # ★(a) new_artists.json の内容を取り込む（重複は追加せず leftover に残す）
    new_entries = load_new_entries()
    leftover = []
    if new_entries:
        if not isinstance(parsed, list):
            sys.exit("artists.json は配列である必要があります")
        leftover = merge_new_entries(parsed, new_entries)

    # 採番・補完・検証・ruby順の並び替え。エラーがあれば、壊れたデータを保存・配信しないよう中止する
    artists, errors, warnings, infos = normalize(parsed)
    for line in infos:
        print("INFO :", line)
    for line in warnings:
        print("WARN :", line)
    if errors:
        for line in errors:
            print("ERROR:", line)
        sys.exit("artists.json にエラーがあるため中止しました")

    # push（編集直後）の時は、URLが未設定のアーティストだけをSpotifyで検索する。
    # 毎朝の定期実行・手動実行の時は、従来どおり全員のURLを確認する（API呼び出しを節約するため）
    FULL_CHECK = os.environ.get("GITHUB_EVENT_NAME", "") != "push"

    token = get_spotify_token()
    if not token:
        # トークンが取れなくても、整形（採番・並び替え）の結果だけは下で保存する
        print("アクセストークンの取得に失敗したため、URL更新はスキップします。")

    updated_count = 0
    if token:
        used_ids = {a["spotify_artist_id"] for a in artists if a.get("spotify_artist_id")}
        for artist in artists:
            name = artist.get("name")
            current_url = artist.get("url")

            if not name:
                continue

            new_url = search_this_is_playlist(artist, token) if (FULL_CHECK or not current_url) else None

            # 見つからなかった場合は、既存のURLをそのまま維持する（空に上書きしない）
            if new_url and new_url != current_url:
                print(f"【更新成功】 {name}: {current_url} -> {new_url}")
                artist["url"] = new_url
                updated_count += 1
            else:
                print(f"【維持】 {name}")

            # spotify_artist_id が空の時だけ補完する（手動で入れた値は上書きしない）
            if not artist.get("spotify_artist_id"):
                sid = search_artist_id(artist, token, used_ids)
                if sid:
                    artist["spotify_artist_id"] = sid
                    used_ids.add(sid)
                    print(f"【ID補完】 {name}: {sid}")

    # ★(b) 保存処理
    new_text = dump_text(artists)
    # 内容が同じなら書き込まない（update.yml 側も、差分が無ければコミットしない）
    if new_text != original_text:
        with open(json_path, "w", encoding="utf-8") as f:
            f.write(new_text)
        print(f"保存しました（URL更新 {updated_count} 件／整形を含む）。")
    else:
        print("更新が必要な内容はありませんでした。")

    # 取り込み済みの new_artists.json を空に戻す（追加できなかった分だけ残す）
    if os.path.exists(NEW_PATH):
        rest_text = (json.dumps(leftover, ensure_ascii=False, indent=2) + "\n") if leftover else "[]\n"
        with open(NEW_PATH, "r", encoding="utf-8") as f:
            current = f.read()
        if current != rest_text:
            with open(NEW_PATH, "w", encoding="utf-8") as f:
                f.write(rest_text)

if __name__ == "__main__":
    main()
