import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
import discord
from discord.ui import Button, View
import requests
import asyncio
import aiohttp
import os
import io
from dotenv import load_dotenv
from datetime import datetime, timedelta, timezone
import pandas as pd
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
import gspread
from oauth2client.service_account import ServiceAccountCredentials
import json
from gspread_formatting import set_column_width as g_set_width
import time

# --- 서버 설정 (Koyeb 유지용) ---
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"OK")
    
    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

# 1. 구글 시트 버튼 (링크 연결형)
class GoogleSheetButton(discord.ui.Button):
    def __init__(self, players_data):
        super().__init__(label="Google Sheet", style=discord.ButtonStyle.success)
        self.players_data = players_data

    async def callback(self, interaction: discord.Interaction):

        try:
            await interaction.response.defer(ephemeral=True)
        except discord.errors.NotFound:
            # 이미 만료된 상호작용이라면 무시하거나 로그만 남김
            print("상호작용이 만료되어 defer를 할 수 없습니다.")
            return
        
        status_msg = await interaction.followup.send(
            "⏳ 구글 스프레드시트를 생성 중입니다. 잠시만 기다려 주세요...", 
            ephemeral=True
        )
        
        try:
            # 환경 변수 및 인증 로직
            creds_json_str = os.environ.get("CREDENTIALS_JSON")
            creds_info = json.loads(creds_json_str)
            if "private_key" in creds_info:
                creds_info["private_key"] = creds_info["private_key"].replace("\\n", "\n")
            
            scope = ["https://spreadsheets.google.com/feeds", "https://www.googleapis.com/auth/drive"]
            creds = ServiceAccountCredentials.from_json_keyfile_dict(creds_info, scope)
            client = gspread.authorize(creds)

            # 시트 열기 (URL 방식이 가장 확실해)
            sheet_url = "https://docs.google.com/spreadsheets/d/1ZXTm4gkUCoHlpsyk42h58bbGRaicRMwVPaa-90IKAYg/edit?hl=ko"
            doc = client.open_by_url(sheet_url)
            sheet = doc.get_worksheet(0)

            today_date = datetime.now().strftime("%Y-%m-%d")
            doc.update_title(f"{today_date} Clan Ranking")
            sheet.update_title(f"{today_date} Ranking")

            # 2. 헤더 설정 (순서 변경: Ranking -> Trophies)
            headers = ["Name", "Tag", "Clan", "Clan Tag", "Global Ranking", "Trophies"]
            rows = [headers]

            # 💡 [대체] 이미 players_data에 담겨있는 값을 꺼내 쓰기만 함
            for p in self.players_data:
                rows.append([
                    p['name'], 
                    p['tag'], 
                    p.get('clan', {}).get('name', 'N/A'),
                    p.get('clan_tag', 'N/A'),
                    p.get('global_rank', '0'), # 미리 수집된 값 사용
                    p['trophies']
                ])

            # 출력할 시트 주소
            sheet_url = "https://docs.google.com/spreadsheets/d/1ZXTm4gkUCoHlpsyk42h58bbGRaicRMwVPaa-90IKAYg"

            # ---------------------------------------------------------
            # 🔄 디자인 유지형 데이터 업데이트
            # ---------------------------------------------------------
            
            # 1. 기존 데이터 "값"만 지우기 (디자인은 보존됨)
            # A1부터 F열의 아주 먼 곳(예: 500행)까지 값만 삭제
            sheet.batch_clear(["A1:F500"]) 

            # 2. 새 데이터 넣기
            # 'RAW' 모드로 넣어야 수식이나 서식이 깨지지 않고 값만 들어감
            sheet.update('A1', rows, value_input_option='RAW')

            await status_msg.edit(
                content=f"📗 구글 스프레드시트 최신화가 완료되었습니다!\n🔗 [실시간 랭킹 확인하기]({sheet_url})"
            )

        except Exception as e:
            # ❗ 가장 바깥쪽 예외 처리: 인증 실패, 시트 접근 불가 등 대비
            print(f"❌ Google Sheet Error: {e}")
            await interaction.followup.send(f"❌ 시트 업데이트 중 오류 발생: {e}", ephemeral=True)

    
class RankingView(View):
    def __init__(self, players_data, title, fetch_func):
        super().__init__(timeout=None)

        # 💡 중복 제거 로직: 태그를 기준으로 가장 먼저 발견된 데이터만 유지
        seen = set()
        unique_players = []
        for p in players_data:
            if p['tag'] not in seen:
                unique_players.append(p)
                seen.add(p['tag'])

        self.players_data = unique_players #players_data
        self.title = title
        self.fetch_func = fetch_func
        self.current_page = 0
        self.chunk_size = 100
        self.update_chunks()

        # 페이지가 1개 이하일 경우 네비게이션 버튼 제거
        if len(self.chunks) <= 1:
            self.remove_item(self.prev_button)
            self.remove_item(self.next_button)
        
        # 채널 B(연합 랭킹)일 때만 구글 시트와 다운로드 버튼 추가
        if "Korea Ranking" not in self.title:
            self.add_item(GoogleSheetButton(self.players_data))

    '''def update_chunks(self):
        all_lines = []
        is_korea_ranking = "Korea Ranking" in self.title

        for idx, p in enumerate(self.players_data, 1):
            player_name = p['name']
            rank_val = p.get('rank', idx)
            trophy_val = p['trophies']
            clan_info = p.get("clan")
            clan_name = clan_info.get("name", "") if clan_info else ""
            
            if is_korea_ranking:
                display_text = f"{player_name} ({trophy_val})"
                if "백의" in clan_name:
                    line = f"{rank_val}. [**{display_text} (백의)**](https://clashofclans.com)"
                elif "적의" in clan_name:
                    line = f"{rank_val}. [**{display_text} (적의)**](https://clashofclans.com)"
                elif ("신의" in clan_name):
                    line = f"{rank_val}. [**{display_text} (신의)**](https://clashofclans.com)"
                elif ("KoreaClan" in clan_name):
                    line = f"{rank_val}. [**{display_text} (KoreaClan)**](https://clashofclans.com)"
                elif ("Onda2" in clan_name):
                    line = f"{rank_val}. [**{display_text} (Onda2)**](https://clashofclans.com)"
                elif ("On다" in clan_name):
                    line = f"{rank_val}. [**{display_text} (On다)**](https://clashofclans.com)"
                elif ("백의CWL" in clan_name):
                    line = f"{rank_val}. [**{display_text} (백의CWL)**](https://clashofclans.com)"
                elif ("노력" in clan_name):
                    line = f"{rank_val}. [**{display_text} (노력)**](https://clashofclans.com)"
                else:
                    line = f"{rank_val}. {player_name} ({trophy_val})"
            else:
                rank_str = f"{rank_val:>2}"
                trophy_str = f"{trophy_val:>4}"
                line = f"[`{rank_str}`](https://clashofclans.com) `{trophy_str}` {player_name} | {clan_name}"

            all_lines.append(line)
            
        self.chunks = [all_lines[i : i + self.chunk_size] for i in range(0, len(all_lines), self.chunk_size)]'''

    
    def update_chunks(self):
        all_lines = []
        is_korea_ranking = "Korea Ranking" in self.title
        target_clans = ["백의", "적의", "신의", "KoreaClan", "Onda2", "On다", "백의CWL", "노력"]

        for idx, p in enumerate(self.players_data, 1):
            player_name = p['name']
            rank_val = p.get('rank', idx)
            trophy_val = p['trophies']
            clan_info = p.get("clan")
            clan_name = clan_info.get("name", "") if clan_info else ""
            
            if is_korea_ranking:
                # 1. 등락폭 계산
                prev_rank = p.get('previousRank')
                if prev_rank is None or prev_rank <= 0:
                    diff_str = "(NEW)"
                else:
                    diff = prev_rank - rank_val
                    if diff > 0:
                        diff_str = f"(▲{diff})"
                    elif diff < 0:
                        diff_str = f"(▽{abs(diff)})"
                    else:
                        diff_str = "(-)"

                # 2. 소속 클랜 확인 (파란 글씨 대상 여부)
                matched_clan = next((c for c in target_clans if c in clan_name), None)

                # 3. 줄 포맷팅 (클랜 랭킹과 동일한 정렬)
                rank_str = f"{rank_val:>2}"
                trophy_str = f"{trophy_val:>4}"

                if matched_clan:
                    # 우리 클랜원인 경우: 클랜명 표시 + 파란 글씨 링크
                    line = f"[`{rank_str}` `{trophy_str}` **{player_name} ({matched_clan}) {diff_str}**](https://clashofclans.com)"
                else:
                    # 일반 유저인 경우: 기본 텍스트
                    line = f"`{rank_str}` `{trophy_str}` {player_name} {diff_str}"
            else:
                rank_str = f"{rank_val:>2}"
                trophy_str = f"{trophy_val:>4}"
                line = f"[`{rank_str}`](https://clashofclans.com) `{trophy_str}` {player_name} | {clan_name}"

            all_lines.append(line)
            
        self.chunks = [all_lines[i : i + self.chunk_size] for i in range(0, len(all_lines), self.chunk_size)]

    def create_embed(self):

        description="\n".join(self.chunks[self.current_page])

        # 2. 안전하게 4000자에서 커트 (디스코드 제한은 4096자)
        if len(description) > 4000:
            description = description[:3997] + "..."

        embed = discord.Embed(
            title=self.title,
            description=description,
            color=0x1ABC9C,
        )
        # 푸터 날짜 고정 또는 datetime.now().strftime('%Y-%m-%d %H:%M') 사용 가능
        embed.set_footer(text=f"Page {self.current_page + 1}/{len(self.chunks)} • 오늘 오후 14:00")
        return embed

    @discord.ui.button(label="◀", style=discord.ButtonStyle.primary)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.current_page = (self.current_page - 1) % len(self.chunks)
        await interaction.response.edit_message(embed=self.create_embed(), view=self)

    @discord.ui.button(label="▶", style=discord.ButtonStyle.primary)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.current_page = (self.current_page + 1) % len(self.chunks)
        await interaction.response.edit_message(embed=self.create_embed(), view=self)

def run_server():
    server = HTTPServer(('0.0.0.0', 8000), Handler)
    server.serve_forever()

threading.Thread(target=run_server).start()

load_dotenv()
TOKEN = os.environ["DISCORD_TOKEN"]
API_KEY = os.environ["CLASH_API_KEY"]
CHANNEL_ID_A = int(os.environ["CHANNEL_ID_A"]) # 전체 로컬 랭킹용
CHANNEL_ID_B = int(os.environ["CHANNEL_ID_B"]) # 클랜 전용 랭킹용
# CLAN_TAG = os.environ["CLAN_TAG"]

intents = discord.Intents.default()
intents.message_content = True
client = discord.Client(intents=intents)

def get_top_players():
    url = "https://api.clashofclans.com/v1/locations/32000216/rankings/players"

    headers = {
        "Authorization": f"Bearer {API_KEY}"
    }

    # Koyeb 환경 변수에 저장된 프록시 주소
    proxy_url = os.environ.get("PROXY_URL")

    proxies = {
        "http": proxy_url,
        "https": proxy_url,
    }

    try:
        # 프록시를 통한 API 요청
        res = requests.get(
            url,
            headers=headers,
            proxies=proxies,
            timeout=15
        )

        print(f"[API 호출 상태 코드] {res.status_code}")

        if res.status_code == 200:
            players = res.json().get("items", [])

            # 출력
            '''for idx, p in enumerate(players, start=1):
                print(
                    f"{idx}. "
                    f"{p.get('name', 'Unknown')} "
                    f"({p.get('tag', 'NoTag')}) "
                    f"- {p.get('trophies', 0)} trophies"
                )'''

            return players

        else:
            print(f"[API 오류] {res.text}")
            return []

    except Exception as e:
        print(f"프록시 연결 실패: {e}")
        return []
    
async def get_clan_members(clan_tag):
    # 1. 태그 정규화 (# 제거 후 %23 부착)
    clean_tag = clan_tag.strip().replace("#", "")
    url = f"https://api.clashofclans.com/v1/clans/%23{clean_tag}/members"

    headers = {
        "Authorization": f"Bearer {API_KEY}"
    }

    # 2. 프록시 설정 (Koyeb 환경 변수에서 가져오기)
    proxy_url = os.environ.get("PROXY_URL")

    try:
        # 3. aiohttp를 사용하여 비동기로 프록시 요청
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers, proxy=proxy_url, timeout=15) as res:

                if res.status == 200:
                    data = await res.json()
                    members = data.get("items", [])

                    # 트로피 기준 내림차순 정렬
                    sorted_members = sorted(
                        members,
                        key=lambda x: int(x.get("trophies", 0)),
                        reverse=True
                    )
                    return sorted_members

                else:
                    print(f"[클랜 API 에러] 상태 코드: {res.status}")
                    error_text = await res.text()
                    print(error_text)
                    return []

    except Exception as e:
        print(f"[예외 발생] {e}")
        return []

# 국내 랭킹 명령어를 처리하는 함수
async def send_ranking_with_buttons(channel, players, title, fetch_func):

    print("SEND", title, channel.id)

    # 1. 채널 B(연합 랭킹)일 때만 미리 상세 데이터(Global Rank) 수집
    if "Korea Ranking" not in title:
        api_headers = {"Authorization": f"Bearer {API_KEY}"}
        proxy_url = os.environ.get("PROXY_URL")
        async with aiohttp.ClientSession() as session:
            for p in players:
                safe_tag = p['tag'].replace("#", "%23")

                try:
                    async with session.get(
                        f"https://api.clashofclans.com/v1/players/{safe_tag}",
                        headers=api_headers,
                        proxy=proxy_url,
                        timeout=5
                    ) as res:

                        if res.status == 200:
                            data = await res.json()

                            p['global_rank'] = (
                                data.get("legendStatistics", {})
                                    .get("currentSeason", {})
                                    .get("rank", "0")
                            )

                        else:
                            p['global_rank'] = "N/A"

                except Exception as e:
                    p['global_rank'] = "N/A"

                await asyncio.sleep(0.01)
    
    # 3. 버튼 뷰 생성 및 전송
    view = RankingView(players, title, fetch_func)
    await channel.send(embed=view.create_embed(), view=view)


async def daily_task(channel_a, channel_b):
    KST = timezone(timedelta(hours=9))

    while True:
        now_kst = datetime.now(KST)
        target_time = now_kst.replace(hour=14, minute=5, second=0, microsecond=0)

        if now_kst >= target_time:
            target_time += timedelta(days=1)

        wait_seconds = (target_time - now_kst).total_seconds()
        print(f"[예약] 다음 정기 출력까지 {int(wait_seconds)}초 대기")
        await asyncio.sleep(wait_seconds)

        now_kst = datetime.now(KST)
        date_str = now_kst.strftime("%m/%d-%-I %p")
        
        players = get_top_players()
        if players:
            await send_ranking_with_buttons(channel_a, players, f"Korea Ranking ({date_str})", fetch_func=get_top_players)

        # 2. 채널 B (통합 클랜 랭킹: 백의, 적의, 신의)
        # 환경 변수에서 3개 클랜 태그를 각각 가져옴
        clan_info_list = [
            {"name": "백의", "tag": os.environ.get("CLAN_TAG_WHITE")},
            {"name": "적의", "tag": os.environ.get("CLAN_TAG_RED")},
            {"name": "신의", "tag": os.environ.get("CLAN_TAG_GOD")},
            {"name": "백의종군", "tag": os.environ.get("CLAN_TAG_BJ")},
            {"name": "Onda2", "tag": os.environ.get("CLAN_TAG_ONDA2")},
            {"name": "On다", "tag": os.environ.get("CLAN_TAG_ONDA")},
            {"name": "KoreaClan", "tag": os.environ.get("CLAN_TAG_KOREA")},
            {"name": "백의CWL", "tag": os.environ.get("CLAN_TAG_CWL")},
            {"name": "노력", "tag": os.environ.get("CLAN_TAG_NO")}
        ]

        all_combined_members = []

        for info in clan_info_list:
            tag = info["tag"]
            if not tag: continue # 태그가 설정 안 되어 있으면 패스
            
            members = await get_clan_members(tag)
            if members:
                for m in members:
                    m['clan'] = {'name': info["name"]}
                    m['clan_tag'] = tag
                    all_combined_members.append(m)
                        

        if all_combined_members:
            # 1. 전체 인원을 트로피 순으로 정렬
            all_combined_members.sort(key=lambda x: int(x.get('trophies', 0)), reverse=True)

            all_combined_members = [m for m in all_combined_members if int(m.get('trophies', 0)) >= 4000]
            
            # 2. 상위 50명만 컷
            top_50_combined = all_combined_members[:100]
            
            # 3. 1등부터 순위 새로 매기기
            for idx, m in enumerate(top_50_combined, 1):
                m['rank'] = idx
            
            # 4. 채널 B에 전송
            # 제목에 "Korea"가 안 들어가니까 아까 설정한 대로 파란색 링크 없이 출력될 거야
            await send_ranking_with_buttons(
                channel_b, 
                top_50_combined, 
                f"Clan Ranking ({date_str})",
                fetch_func=None # 통합 데이터는 새로고침 로직이 복잡하니 일단 제외
            )

        print(f"[{datetime.now(KST).strftime('%Y-%m-%d %H:%M:%S')}] 모든 랭킹 전송 완료!")
        await asyncio.sleep(60)

# 🔥 1. 최초 실행 여부를 확인하기 위한 플래그 변수 선언
is_task_started = False

@client.event
async def on_ready():
    global is_task_started  # 전역 변수 사용 선언
    print(f"Logged in as {client.user}")
    
    try:
        # 두 개의 채널 객체를 각각 가져오기
        channel_a = await client.fetch_channel(CHANNEL_ID_A)
        channel_b = await client.fetch_channel(CHANNEL_ID_B)
        
        print(f"채널 연결 성공: {channel_a.name}, {channel_b.name}")
        
        # 🔥 2. 플래그가 False일 때(최초 1회)만 루프 실행
        if not is_task_started:
            asyncio.create_task(daily_task(channel_a, channel_b))
            is_task_started = True  # 실행 상태로 변경
            print("모든 자동화 작업(멀티 채널)이 시작되었습니다.")
        else:
            print("🔄 재연결 감지: 자동화 루프가 이미 실행 중이므로 중복 생성을 건너뜁니다.")
        
    except discord.errors.Forbidden:
        print("❌ 권한 오류: 봇이 채널 중 하나에 접근할 권한이 없습니다.")
    except Exception as e:
        print(f"❌ 오류 발생: {e}")




@client.event
async def on_message(message):
    if message.author.bot:
        return

    if message.content == "!test":
        await message.channel.send("🔄 랭킹 출력 테스트를 시작합니다...")
        
        channel_a = await client.fetch_channel(CHANNEL_ID_A)
        channel_b = await client.fetch_channel(CHANNEL_ID_B)
        
        KST = timezone(timedelta(hours=9))
        date_str = datetime.now(KST).strftime("%m/%d-%I %p") # 윈도우/리눅스 호환을 위해 %-I 대신 %I 권장

        # 1. Korea Ranking 테스트
        players = get_top_players()
        if players:
            await send_ranking_with_buttons(channel_a, players, f"Korea Ranking ({date_str})", fetch_func=get_top_players)

        # 2. Clan Ranking 테스트
        clan_info_list = [
            {"name": "백의", "tag": os.environ.get("CLAN_TAG_WHITE")},
            {"name": "적의", "tag": os.environ.get("CLAN_TAG_RED")},
            {"name": "신의", "tag": os.environ.get("CLAN_TAG_GOD")},
            {"name": "백의종군", "tag": os.environ.get("CLAN_TAG_BJ")},
            {"name": "Onda2", "tag": os.environ.get("CLAN_TAG_ONDA2")},
            {"name": "On다", "tag": os.environ.get("CLAN_TAG_ONDA")},
            {"name": "KoreaClan", "tag": os.environ.get("CLAN_TAG_KOREA")},
            {"name": "백의CWL", "tag": os.environ.get("CLAN_TAG_CWL")},
            {"name": "노력", "tag": os.environ.get("CLAN_TAG_NO")}
        ]

        all_combined_members = []
        for info in clan_info_list:
            tag = info["tag"]
            if not tag:
                print(f"⚠️ 환경변수 누락: {info['name']}")
                continue
            
            members = await get_clan_members(tag)
            print(f"[{info['name']}] 불러온 인원 수: {len(members)}") # 디버깅용 로그
            
            if members:
                for m in members:
                    m['clan'] = {'name': info["name"]}
                    m['clan_tag'] = tag
                    all_combined_members.append(m)
                        

        print(f"필터링 후 총 합산 인원: {len(all_combined_members)}명")

        if all_combined_members:
            all_combined_members.sort(key=lambda x: int(x.get('trophies', 0)), reverse=True)
            all_combined_members = [m for m in all_combined_members if int(m.get('trophies', 0)) >= 4000]
            top_100_combined = all_combined_members[:100]
            
            for idx, m in enumerate(top_100_combined, 1):
                m['rank'] = idx
            
            await send_ranking_with_buttons(
                channel_b, 
                top_100_combined, 
                f"Clan Ranking ({date_str})",
                fetch_func=None
            )
            await message.channel.send("✅ 테스트 완료!")
        else:
            await message.channel.send("❌ 합산된 클랜원 데이터가 0명입니다. Koyeb 로그를 확인하세요.")





client.run(TOKEN)