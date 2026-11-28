"""더블클릭으로 콘솔 창 없이 캐런 창 모드 실행 (python -m karen.main --gui 와 같음)."""
import os
import sys

os.chdir(os.path.dirname(os.path.abspath(__file__)))  # 코파일럿 키(패키지)로 켜도 작업 폴더가 프로젝트가 되게

sys.argv[1:] = ["--gui", *sys.argv[1:]]

from karen.main import main  # noqa: E402

main()
