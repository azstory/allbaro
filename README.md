# 올바로 계량증명서 도우미

Windows PC에서 KoboldCpp로 사진을 읽고 올바로 등록 파일을 준비합니다.

## 처음 실행

1. Windows PC에 Git과 Python 3.8 이상을 준비합니다.
2. PowerShell에서 `git clone https://github.com/azstory/allbaro.git "$env:USERPROFILE\allbaro"`를 실행합니다.
3. 기존 KoboldCpp에서 이미지 모델과 대응 mmproj를 포트 5001로 실행합니다.
4. 내려받은 폴더에서 `Start_Allbaro_Local.cmd`를 실행하고 http://127.0.0.1:8790/ 을 엽니다.

## 업데이트

올바로 서버 창만 닫고 같은 폴더의 `Update_Allbaro.cmd`를 실행합니다.
업데이트에 성공하면 올바로 서버가 다시 시작됩니다. KoboldCpp는 켜 둡니다.
로컬에서 수정한 파일이 있으면 Git이 충돌 가능성을 알려주며 덮어쓰지 않습니다.

사진에서 읽은 값은 원본과 대조하세요. 인수일자를 확인한 뒤 등록 파일을 준비할 수 있습니다.
올바로 공식 로그인 링크는 공식 사이트를 엽니다. 최종 등록은 올바로에서 직접 확인합니다.
기존 외부 접속에는 로컬 웹 서버 포트 8790을 대상으로 하는 Caddy 설정을 사용합니다.

## PC 로그인 세션으로 자동 등록 시험판

1. Windows PC에 Chrome을 준비하고 PowerShell에서 처음 한 번 `py -3 -m pip install playwright`를 실행합니다.
2. 기존 올바로 서버 창을 닫습니다. KoboldCpp와 Caddy는 계속 실행합니다.
3. PowerShell에서 아래 명령으로 등록 서버를 시작합니다.

   ```powershell
   Set-Location "$env:USERPROFILE\allbaro"
   py -3 -X utf8 .\server.py --register
   ```

4. 자동으로 열리는 전용 Chrome에서 올바로에 직접 로그인합니다. 처음에는 ‘현장정보 → 영상정보 및 계량값’ 화면을 열어 두세요.
5. 아이폰의 HTTPS 접속 화면에서 사진을 고르고 인식값과 처리자 인계서 인수일자를 확인합니다.
   ‘PC 로그인 세션으로 자동 등록’을 펼쳐 터미널에 나온 **등록 키**를 넣고 ‘올바로 자동 등록’을 누릅니다.
   등록 키는 서버를 다시 실행할 때 바뀝니다. 올바로 아이디·비밀번호는 공식 Chrome 화면에만 입력합니다.

차량번호·인수일자 일치 행이 한 건이고 첨부 목록에서 사진을 확인하면 저장을 시도합니다.
‘저장 후 확인 필요’ 상태에서는 재요청 전에 PC의 올바로 목록에서 먼저 확인하세요.
서버를 재시작하면 요청 상태와 사진 중복 감지 기록이 초기화됩니다.
실제 사이트 위젯과 저장 완료 문구는 계정에 로그인한 PC에서 검증이 필요합니다.
