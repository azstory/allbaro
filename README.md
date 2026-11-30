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
