#!/bin/bash
# 맥에서 봇을 매일 자동 실행하도록 등록합니다.
#  - 추천 모드(기본): 매일 06:30 KST — 미국 정규장 마감(겨울 06:00 / 여름 05:00) 직후 종가로 신호를 계산하고 맥 알림
#  - 실전 모드(--live): 매일 00:30 KST — 미국 정규장 중에 주문 (서머타임 여부와 상관없이 장중)
#  - 예약 시간에 맥이 자고 있었으면 깨어날 때 바로 실행되고, 맥을 켜고 로그인할 때도 한 번 실행돼요.
#    (같은 종가로는 알림을 두 번 보내지 않아요)
#
# 사용법:
#   ./install_schedule.sh            # 기본: config.py 설정대로 (추천 모드면 추천만, 아니면 테스트 모드)
#   ./install_schedule.sh --live     # 실전 모드로 등록 (.env 의 LIVE_TRADING=true 도 필요)
#   ./install_schedule.sh --remove   # 등록 해제
#   RUN_AT=07:00 ./install_schedule.sh   # 시간을 직접 정하기
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
LABEL="com.user.goldencrossbot"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
PY="${PYTHON:-$(command -v python3)}"

if [ "$1" == "--remove" ]; then
  launchctl unload "$PLIST" 2>/dev/null || true
  rm -f "$PLIST"
  echo "자동 실행을 해제했어요."
  exit 0
fi

EXTRA=""
DEFAULT_AT="06:30"
if [ "$1" == "--live" ]; then EXTRA="<string>--live</string>"; DEFAULT_AT="00:30"; fi
RUN_AT="${RUN_AT:-$DEFAULT_AT}"
H=$((10#${RUN_AT%%:*})); M=$((10#${RUN_AT##*:}))

mkdir -p "$HOME/Library/LaunchAgents" "$DIR/logs"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$PY</string>
    <string>$DIR/bot.py</string>
    $EXTRA
  </array>
  <key>WorkingDirectory</key><string>$DIR</string>
  <key>StartCalendarInterval</key>
  <dict><key>Hour</key><integer>$H</integer><key>Minute</key><integer>$M</integer></dict>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>$DIR/logs/launchd.out</string>
  <key>StandardErrorPath</key><string>$DIR/logs/launchd.err</string>
</dict>
</plist>
EOF
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"
echo "등록 완료: 매일 $RUN_AT 실행 ($([ -n "$EXTRA" ] && echo "실전(--live)" || echo "추천") 모드)"
echo "파이썬: $PY"
echo "맥이 잠자기 상태면 실행이 안 될 수 있어요. 아래 명령으로 매일 00:25에 깨우도록 설정할 수 있어요:"
printf -v WAKE "%02d:%02d:00" $(( (H*60+M-5+1440)/60%24 )) $(( (H*60+M-5+1440)%60 ))
echo "  sudo pmset repeat wakeorpoweron MTWRFSU $WAKE"
