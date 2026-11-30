import { useState } from "react";
import type { Game } from "../api/games";

function formatPrice(price: number | null): string {
  if (price === null) return "";
  if (price === 0) return "무료";
  // price는 수집 시점 통화 기준 cent 단위 원본 값 (지역/통화 정규화는 아직 안 함).
  return `$${(price / 100).toFixed(2)}`;
}

// 수집된 주소(game.header_image)가 없을 때만 쓰는 구형 CDN 경로 — 최근 게임은
// 해시 포함 경로라 404가 난다 (DATA_PIPELINE_DESIGN.md 참고). 이미지를 못 받으면
// onError로 이미지 자리를 숨기고 배경만 보여준다.
function fallbackImageUrl(appid: number): string {
  return `https://cdn.akamai.steamstatic.com/steam/apps/${appid}/header.jpg`;
}

interface Props {
  game: Game;
  onClick?: (appid: number) => void;
}

export default function GameCard({ game, onClick }: Props) {
  const [imageFailed, setImageFailed] = useState(false);

  return (
    <div className="game-card" onClick={() => onClick?.(game.appid)}>
      <div className="game-card-image">
        {!imageFailed && (
          <img
            src={game.header_image ?? fallbackImageUrl(game.appid)}
            alt=""
            loading="lazy"
            onError={() => setImageFailed(true)}
          />
        )}
      </div>
      <div className="game-card-body">
        <div className="game-card-name">{game.name}</div>
        <div className="game-card-genre">{game.genre}</div>
        <div className="game-card-meta">
          {game.review_pct !== null && (
            <span className="game-card-review">{game.review_pct}% 긍정</span>
          )}
          <span className="game-card-price">{formatPrice(game.price)}</span>
        </div>
      </div>
    </div>
  );
}
