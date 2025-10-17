# Wox 2용 Recoll 문서 검색 플러그인

> 한국어 | [English](README.md)

Wox 런처에서 직접 Recoll을 사용하여 문서를 검색할 수 있는 Wox 2 플러그인입니다.

## 🚀 기능

- **다중 프로필 지원**: 여러 Recoll 데이터베이스를 동시에 검색
- **병렬 검색**: 멀티스레딩을 사용하여 모든 프로필을 병렬로 검색하여 빠른 결과 제공
- **포괄적인 문서 정보 표시**:
  - 프로필 이름 (어떤 데이터베이스에서 온 문서인지 표시)
  - 문서 제목
  - 저자 정보
  - 수정 날짜
  - MIME 타입
  - 요약/미리보기
- **다양한 작업**:
  - 기본 프로그램으로 문서 열기
  - 파일 경로를 클립보드에 복사
- **사용자 정의 recollq 플래그**: recollq 검색에 추가 명령줄 플래그 사용 가능
- 크로스 플랫폼 지원 (Windows, Linux, macOS)

## 📦 설치

1. Wox 플러그인 디렉토리로 이동:
   - **macOS**: `~/.wox/wox-user/plugins/`
   - **Windows**: `%APPDATA%\Wox\plugins\`
   - **Linux**: `~/.config/wox/plugins/`

2. 이 저장소를 플러그인 디렉토리에 클론하거나 다운로드

3. 시스템에 Recoll 설치:
   - **macOS**: `brew install recoll`
   - **Linux**: `apt install recoll` 또는 `dnf install recoll`
   - **Windows**: http://www.recoll.org/ 에서 다운로드

4. Wox 재시작

## 📋 필요 사항

### 필수
- **Python 3.10+**
- **Recoll** - 데스크톱 및 웹 인터페이스를 갖춘 전문 검색 도구
  - macOS: `brew install recoll`
  - Linux: `apt install recoll` 또는 `dnf install recoll`
  - Windows: http://www.recoll.org/ 에서 다운로드

## ⚙️ 설정

플러그인에서 Recoll 설정을 구성하세요:

```json
{
  "recoll-path": "/usr/local/bin/recollq",
  "extra-flags": "-a",
  "profiles": [
    {
      "profile": "기본",
      "recoll-config": "~/.recoll"
    },
    {
      "profile": "문서",
      "recoll-config": "~/.recoll-docs"
    },
    {
      "profile": "업무",
      "recoll-config": "~/.recoll-work"
    }
  ]
}
```

### 설정 필드

- **recoll-path**: recollq 바이너리의 전체 경로. 비워두면 PATH에서 검색합니다.
  - 예시: `/usr/local/bin/recollq`
- **extra-flags**: recollq에 전달할 추가 명령줄 플래그
  - 예시: `-a` (모든 필드 표시)
  - 예시: `-a -A` (모든 필드와 요약 표시)
- **profiles**: 검색할 Recoll 데이터베이스 설정 배열
  - 각 프로필은 `profile` 이름과 Recoll 설정 디렉토리 경로인 `recoll-config`를 가져야 합니다

## 🔍 사용법

### 트리거 키워드

- `*` - 전역 트리거 (모든 쿼리 검색)
- `recoll` - 명시적 문서 검색 트리거

### 쿼리 예제

#### 단순 쿼리
```
recoll 머신 러닝
```
"머신 러닝"을 포함하는 문서 검색

#### 필드별 검색
```
recoll author:홍길동 title:보고서
```
저자가 "홍길동"이고 제목에 "보고서"가 포함된 문서 검색

#### 파일 타입 검색
```
recoll ext:pdf 예산
```
"예산"이 포함된 PDF 파일 검색

### 지원되는 Recoll 쿼리 문법

플러그인은 쿼리를 Recoll에 직접 전달하므로, Recoll의 모든 쿼리 문법을 사용할 수 있습니다:
- `author:` - 저자로 검색
- `title:` - 문서 제목에서 검색
- `ext:` - 파일 확장자로 검색
- `dir:` - 특정 디렉토리에서 검색
- `mime:` - MIME 타입으로 검색
- 불린 연산자: `AND`, `OR`, `NOT`
- 구문: 정확한 구문 검색을 위해 따옴표 사용, 예: `"머신 러닝"`

자세한 내용은 [Recoll 쿼리 언어 문서](http://www.recoll.org/usermanual/webhelp/docs/RCL.SEARCH.LANG.html)를 참조하세요

